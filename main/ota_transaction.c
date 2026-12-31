#include "ota_transaction.h"

#if APP_TB_OTA_INSTALL
#include "esp_app_desc.h"
#include "nvs.h"
#include <stdatomic.h>
#include <string.h>
#include <strings.h>

#define TX_KEY "tb_ota_v1"
#define TX_MAGIC 0x54424f31u
#define RETRY_MS 30000u

typedef struct {
    uint32_t magic, address, rejected;
    app_ota_tb_target_t target;
    uint8_t elf[32];
} intent_t;

enum phase {
    EMPTY, SELECTING, TRIAL, MISMATCH, CONFIRMED, REVERTED, BLOCKED, UNREADABLE
};
static intent_t intent;
static atomic_int phase, report_mid;
static atomic_bool proven, matched, services;
static bool erase_pending;
static uint32_t sent_at, queried_at;
static bool query_started;

static esp_err_t load(intent_t *out)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open("iothub", NVS_READONLY, &h);
    if (err != ESP_OK) return err;
    size_t n = sizeof(*out);
    err = nvs_get_blob(h, TX_KEY, out, &n);
    nvs_close(h);
    if (err != ESP_OK) return err;
    if (n != sizeof(*out) || out->magic != TX_MAGIC || out->rejected > 1 ||
        !out->target.size || !out->target.version[0] ||
        out->target.version[sizeof(out->target.version)-1] || out->target.sha256[64])
        return ESP_FAIL;
    return ESP_OK;
}

static bool persist(const intent_t *record)
{
    nvs_handle_t h;
    if (nvs_open("iothub", NVS_READWRITE, &h) != ESP_OK) return false;
    esp_err_t err = record ? nvs_set_blob(h, TX_KEY, record, sizeof(*record))
                           : nvs_erase_key(h, TX_KEY);
    if (!record && err == ESP_ERR_NVS_NOT_FOUND) err = ESP_OK;
    if (err == ESP_OK) err = nvs_commit(h);
    nvs_close(h);
    if (err != ESP_OK) return false;
    if (!record) return true;
    intent_t check;
    return load(&check) == ESP_OK && !memcmp(record, &check, sizeof(check));
}

void ota_tx_invalidate_snapshot(void)
{
    atomic_store(&proven, false);
    atomic_store(&matched, false);
    atomic_store(&report_mid, 0);
}

void ota_tx_boot(void)
{
    ota_tx_invalidate_snapshot();
    atomic_store(&services, false);
    erase_pending = query_started = false;
    esp_err_t err = load(&intent);
    if (err == ESP_ERR_NVS_NOT_FOUND) {
        atomic_store(&phase, EMPTY);
        return;
    }
    if (err != ESP_OK) {
        atomic_store(&phase, UNREADABLE);
        return;
    }
    if (intent.rejected) {
        atomic_store(&phase, BLOCKED);
        return;
    }
    const esp_partition_t *run = esp_ota_get_running_partition();
    const esp_app_desc_t *app = esp_app_get_description();
    esp_ota_img_states_t state;
    if (!run || !app) {
        atomic_store(&phase, UNREADABLE);
        return;
    }
    if (run->address != intent.address) {
        /* Also covers loss of power between intent commit and boot selection. */
        atomic_store(&phase, REVERTED);
        return;
    }
    if (esp_ota_get_state_partition(run, &state) != ESP_OK) {
        atomic_store(&phase, UNREADABLE);
        return;
    }
    bool same = !strncmp(app->version, intent.target.version, sizeof(app->version)) &&
                !memcmp(app->app_elf_sha256, intent.elf, sizeof(intent.elf));
    if (state == ESP_OTA_IMG_PENDING_VERIFY)
        atomic_store(&phase, same ? TRIAL : MISMATCH);
    else
        atomic_store(&phase, same && state == ESP_OTA_IMG_VALID ? CONFIRMED : REVERTED);
}

const char *ota_tx_select(const esp_partition_t *slot, const app_ota_tb_target_t *target,
                          const esp_app_desc_t *desc)
{
    if (atomic_load(&phase) != EMPTY) return "transaction_busy";
    intent = (intent_t){.magic=TX_MAGIC, .address=slot->address, .target=*target};
    memcpy(intent.elf, desc->app_elf_sha256, sizeof(intent.elf));
    if (!persist(&intent)) return "intent_write_failed";
    atomic_store(&phase, SELECTING);
    erase_pending = false;
    if (esp_ota_set_boot_partition(slot) == ESP_OK) return NULL;
    atomic_store(&phase, REVERTED);
    atomic_store(&matched, true);
    return "select_failed";
}

void ota_tx_services_ready(bool ok)
{
    atomic_store(&services, ok);
}

bool ota_tx_idle(void)
{
    return atomic_load(&phase) == EMPTY;
}

bool ota_tx_trial(void)
{
    int p = atomic_load(&phase);
    return p == TRIAL || p == MISMATCH || p == UNREADABLE;
}

ota_tx_result_t ota_tx_poll(uint32_t elapsed_ms)
{
    if (!ota_tx_trial() || elapsed_ms < 15000u) return OTA_TX_WAIT;
    if (elapsed_ms >= 120000u) {
        ota_tx_rollback();
        return OTA_TX_ROLLBACK_RETURNED;
    }
    if (atomic_load(&phase) != TRIAL || !atomic_load(&services) || !atomic_load(&proven))
        return OTA_TX_WAIT;
    if (esp_ota_mark_app_valid_cancel_rollback() != ESP_OK) return OTA_TX_WAIT;
    atomic_store(&phase, CONFIRMED);
    return OTA_TX_VALID;
}

esp_err_t ota_tx_rollback(void)
{
    /* Keep the intent through reboot, including bootloader-driven rollback. */
    return esp_ota_mark_app_invalid_rollback_and_reboot();
}

bool ota_tx_observe(app_ota_tb_result_t result, const app_ota_tb_target_t *target)
{
    int p = atomic_load(&phase);
    bool valid = result == OTA_TB_DIFFERENT || result == OTA_TB_CURRENT;
    bool same = valid && p != EMPTY && p != UNREADABLE &&
                target->size == intent.target.size &&
                !strcmp(target->version, intent.target.version) &&
                !strcasecmp(target->sha256, intent.target.sha256);
    atomic_store(&matched, same);
    if (!same) atomic_store(&report_mid, 0);
    if (p == EMPTY) return false;
    if (p == SELECTING || p == MISMATCH || p == UNREADABLE) return true;
    if (p == TRIAL) {
        /* Only a solicited response from this ThingsBoard session counts.
         * A change after selection is handled once the new image is valid. */
        atomic_store(&proven, valid || result == OTA_TB_UNASSIGNED);
        return true;
    }
    if (same || (!valid && result != OTA_TB_UNASSIGNED)) return true;
    /* New assignment or confirmed withdrawal. Never publish the old result
     * against a replacement, nor erase a failure on malformed metadata. */
    erase_pending = true;
    atomic_store(&phase, EMPTY);
    return false;
}

void ota_tx_cleanup(void)
{
    if (erase_pending && persist(NULL)) erase_pending = false;
}

bool ota_tx_requery(uint32_t now)
{
    int p = atomic_load(&phase);
    if ((p != TRIAL && p != CONFIRMED && p != REVERTED) ||
        atomic_load(&matched) || (p == TRIAL && atomic_load(&proven))) return false;
    if (query_started && now - queried_at < RETRY_MS) return false;
    query_started = true;
    queried_at = now;
    return true;
}

const char *ota_tx_report(uint32_t now)
{
    if (!atomic_load(&matched) || (atomic_load(&report_mid) > 0 && now - sent_at < RETRY_MS))
        return NULL;
    switch (atomic_load(&phase)) {
    case CONFIRMED: return "UPDATED";
    case REVERTED:  return "FAILED";
    default:        return NULL;
    }
}

void ota_tx_queued(int mid, uint32_t now)
{
    sent_at = now;
    atomic_store(&report_mid, mid);
}

void ota_tx_published(int mid)
{
    if (mid <= 0 || !atomic_compare_exchange_strong(&report_mid, &mid, 0)) return;
    if (atomic_load(&phase) == CONFIRMED) {
        erase_pending = true;
        atomic_store(&phase, EMPTY);
        ota_tx_cleanup();
    } else if (atomic_load(&phase) == REVERTED) {
        intent.rejected = 1;
        /* On storage failure the original intent survives. Next boot may
         * repeat FAILED, but never start an ACK -> NVS retry loop. */
        (void)persist(&intent);
        atomic_store(&phase, BLOCKED);
    }
}
#endif
