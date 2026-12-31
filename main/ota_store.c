#include "ota_transaction.h"
#include "ota_store.h"

#if APP_TB_OTA_INSTALL
#include "esp_app_desc.h"
#include "esp_image_format.h"
#include "esp_ota_ops.h"
#include "psa/crypto.h"
#include <string.h>
#include <strings.h>

#if !CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE
#error "ThingsBoard install requires bootloader rollback"
#endif

static struct {
    const esp_partition_t *slot;
    esp_ota_handle_t handle;
    uint32_t written;
    bool open, sealed;
} store;

void ota_store_cancel(void)
{
    if (store.open) esp_ota_abort(store.handle);
    memset(&store, 0, sizeof(store));
}

static const char *identity(const esp_app_desc_t *desc, const char *version)
{
    if (desc->magic_word != ESP_APP_DESC_MAGIC_WORD) return "bad_app_desc";
    if (strncmp(desc->project_name, "iothub", sizeof(desc->project_name))) return "wrong_project";
    if (strncmp(desc->version, version, sizeof(desc->version))) return "wrong_version";
    return NULL;
}

static bool slot_available(const esp_partition_t *slot)
{
    const esp_partition_t *running = esp_ota_get_running_partition();
    const esp_partition_t *boot = esp_ota_get_boot_partition();
    esp_ota_img_states_t state;
    if (!running || !boot || !slot || boot->address != running->address ||
        slot->address == running->address || slot->type != ESP_PARTITION_TYPE_APP ||
        (slot->subtype != ESP_PARTITION_SUBTYPE_APP_OTA_0 &&
         slot->subtype != ESP_PARTITION_SUBTYPE_APP_OTA_1)) return false;
    esp_err_t err = esp_ota_get_state_partition(running, &state);
    /* A serial bootstrap with empty otadata has no selection record. */
    return err == ESP_ERR_NOT_FOUND ||
           (err == ESP_OK && (state == ESP_OTA_IMG_VALID || state == ESP_OTA_IMG_UNDEFINED));
}

static const char *open_slot(const app_ota_tb_target_t *target, const void *data, size_t len)
{
    esp_image_header_t image;
    esp_image_segment_header_t segment;
    esp_app_desc_t desc;
    const size_t prefix = sizeof(image) + sizeof(segment);
    if (len < prefix + sizeof(desc)) return "short_header";
    const uint8_t *p = data;
    memcpy(&image, p, sizeof(image));
    memcpy(&segment, p + sizeof(image), sizeof(segment));
    memcpy(&desc, p + prefix, sizeof(desc));
    if (image.magic != ESP_IMAGE_HEADER_MAGIC || !image.segment_count ||
        segment.data_len < sizeof(desc) || segment.data_len > target->size - prefix)
        return "bad_image_header";
    if (image.chip_id != CONFIG_IDF_FIRMWARE_CHIP_ID) return "wrong_chip";
    const char *reason = identity(&desc, target->version);
    if (reason) return reason;
    const esp_partition_t *slot = esp_ota_get_next_update_partition(NULL);
    if (!slot_available(slot) || target->size > slot->size) return "slot_unavailable";
    if (esp_ota_begin(slot, OTA_WITH_SEQUENTIAL_WRITES, &store.handle) != ESP_OK)
        return "begin_failed";
    store.slot = slot;
    store.open = true;
    return NULL;
}

const char *ota_store_write(const app_ota_tb_target_t *target, uint32_t offset,
                            const void *data, size_t len)
{
    if (!data || !len || offset != store.written || offset >= target->size ||
        len > target->size - offset) return "write_range";
    if (!offset) {
        const char *reason = open_slot(target, data, len);
        if (reason) return reason;
    }
    if (!store.open || esp_ota_write(store.handle, data, len) != ESP_OK) return "write_failed";
    store.written += len;
    return NULL;
}

/* Hash exactly fw_size bytes read from flash, including the appended digest.
 * esp_partition_get_sha256() on app partitions can return the embedded hash. */
static bool flash_matches(const app_ota_tb_target_t *target)
{
    psa_hash_operation_t op = psa_hash_operation_init();
    uint8_t buf[512], digest[32];
    size_t n = 0;
    if (psa_hash_setup(&op, PSA_ALG_SHA_256) != PSA_SUCCESS) goto fail;
    for (uint32_t pos = 0; pos < target->size;) {
        size_t len = target->size - pos;
        if (len > sizeof(buf)) len = sizeof(buf);
        if (esp_partition_read(store.slot, pos, buf, len) != ESP_OK ||
            psa_hash_update(&op, buf, len) != PSA_SUCCESS) goto fail;
        pos += len;
    }
    if (psa_hash_finish(&op, digest, sizeof(digest), &n) != PSA_SUCCESS ||
        n != sizeof(digest)) goto fail;
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < n; ++i) {
        char pair[] = {digits[digest[i] >> 4], digits[digest[i] & 15]};
        if (strncasecmp(pair, target->sha256 + 2*i, 2)) return false;
    }
    return true;
fail:
    psa_hash_abort(&op);
    return false;
}

const char *ota_store_seal(const app_ota_tb_target_t *target)
{
    if (!store.open || store.written != target->size) return "write_incomplete";
    store.open = false; /* esp_ota_end consumes the handle on failure too. */
    if (esp_ota_end(store.handle) != ESP_OK) return "end_failed";
    esp_partition_pos_t pos = {.offset = store.slot->address, .size = store.slot->size};
    esp_image_metadata_t meta = {0};
    if (esp_image_get_metadata(&pos, &meta) != ESP_OK || meta.image_len != target->size)
        return "image_length";
    esp_app_desc_t desc;
    if (esp_ota_get_partition_description(store.slot, &desc) != ESP_OK) return "read_desc_failed";
    const char *reason = identity(&desc, target->version);
    if (reason) return reason;
    if (!flash_matches(target)) return "flash_mismatch";
    store.sealed = true;
    return NULL;
}

const char *ota_store_select(const app_ota_tb_target_t *target)
{
    if (!store.sealed || !slot_available(store.slot)) return "slot_unavailable";
    store.sealed = false;
    esp_app_desc_t desc;
    if (esp_ota_get_partition_description(store.slot, &desc) != ESP_OK) return "read_desc_failed";
    const char *reason = identity(&desc, target->version);
    return reason ? reason : ota_tx_select(store.slot, target, &desc);
}
#endif
