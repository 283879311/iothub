/* ThingsBoard MQTT firmware receiver. Optional OTA-03 sequential installer.
 * The completed MQTT payload is borrowed for this call only. */
#include "ota_download.h"
#include "ota_transaction.h"
#include "ota_store.h"
#include "psa/crypto.h"
#include <stdio.h>
#include <string.h>
#include <strings.h>

typedef enum { IDLE, WAIT_SUB, RECEIVING, RECHECK, SELECTED, FINISHED } phase_t;
static struct {
    int mid[3];
    bool rejected, refreshing;
#if APP_TB_OTA_INSTALL
    bool busy, cancelled;
#endif
    uint32_t since, refresh_since, id, index, bytes, retries;
    uint32_t started_ms, elapsed_ms;
    uint8_t percent;
    phase_t phase;
    app_ota_tb_target_t target;
    psa_hash_operation_t hash;
    const char *terminal;
} dl;

static const ota_dl_action_t none;

#if APP_TB_OTA_INSTALL
static ota_dl_action_t work(ota_io_t io)
{
    dl.busy = true;
    ota_dl_action_t a = { .id = dl.id, .bytes = dl.bytes, .io = io };
    return a;
}
#endif

static ota_dl_action_t action(const char *status, bool request)
{
    return (ota_dl_action_t){ .status = status, .id = dl.id, .chunk = dl.index,
                              .bytes = dl.bytes, .request = request,
                              .percent = dl.percent, .elapsed_ms = dl.elapsed_ms };
}

/* Only committed blocks advance the transfer. Freeze the rate at the
 * last accepted byte. The empty terminator and verification gate 100%. */
static ota_dl_action_t accepted(uint32_t now)
{
    uint32_t remaining = dl.target.size - dl.bytes;
    dl.bytes += remaining > OTA_DL_BLOCK ? OTA_DL_BLOCK : remaining;
    ++dl.index;
    dl.retries = 0;
    dl.since = now;
    dl.elapsed_ms = now - dl.started_ms;

    /* Slot capacity is 0x1e0000, so multiplication fits in uint32_t. */
    unsigned pct = dl.bytes * 100u / dl.target.size;
    if (pct >= 100u) pct = 99u;
    pct -= pct % OTA_DL_STEP_PCT;
    bool advanced = pct > dl.percent;
    dl.percent = (uint8_t)pct;
    ota_dl_action_t a = action(NULL, true); /* Also request the empty terminator. */
    a.milestone = advanced;
    return a;
}

static void clear_transfer(void)
{
#if APP_TB_OTA_INSTALL
    if (dl.busy) {
        dl.cancelled = true;
        return;
    }
    ota_store_cancel();
#endif
    if (dl.phase == RECEIVING) psa_hash_abort(&dl.hash);
    dl.phase = IDLE;
    dl.terminal = NULL;
    dl.bytes = dl.index = dl.retries = 0;
    dl.started_ms = dl.elapsed_ms = 0;
    dl.percent = 0;
}

void ota_dl_disconnect(void)
{
#if APP_TB_OTA_INSTALL
    ota_tx_invalidate_snapshot();
#endif
    /* Keep the last verified target (or server refusal) in RAM. Reconnects
     * must not re-download an entire verified image or loop on fw/error. */
    if (dl.phase != FINISHED && dl.phase != SELECTED) clear_transfer();
    dl.refreshing = false;
    dl.rejected = true;
    memset(dl.mid, 0, sizeof(dl.mid));
}

void ota_dl_subscriptions(int live, int chunks, int errors)
{
    ota_dl_disconnect();
    dl.mid[0] = live;
    dl.mid[1] = chunks;
    dl.mid[2] = errors;
    dl.rejected = live <= 0 || chunks <= 0 || errors <= 0;
}

static ota_dl_action_t fail(const char *cause)
{
    ota_dl_action_t result = action(cause, false);
    clear_transfer();
    return result;
}

static ota_dl_action_t start_if_ready(uint32_t now)
{
    if (dl.phase != WAIT_SUB || dl.refreshing) return none;
    if (dl.rejected) return fail("subscription_failed");
    if (dl.mid[0] || dl.mid[1] || dl.mid[2]) return none;
    dl.hash = psa_hash_operation_init();
    if (psa_crypto_init() != PSA_SUCCESS ||
        psa_hash_setup(&dl.hash, PSA_ALG_SHA_256) != PSA_SUCCESS) {
        psa_hash_abort(&dl.hash);
        return fail("hash_error");
    }
    dl.started_ms = dl.since = now;
    dl.phase = RECEIVING;
    return action("receiving", true);
}

ota_dl_action_t ota_dl_ack(int mid, bool granted, uint32_t now)
{
    if (mid <= 0) return none;
    for (unsigned i = 0; i < 3; ++i) {
        if (dl.mid[i] == mid) {
            dl.mid[i] = 0;
            if (!granted) dl.rejected = true;
            return start_if_ready(now);
        }
    }
    return none;
}

void ota_dl_refresh(uint32_t now)
{
#if APP_TB_OTA_INSTALL
    /* A partial update might mean a different assignment. A timeout must
     * never revive the old proof or send its outcome against the new job. */
    ota_tx_invalidate_snapshot();
#endif
    /* A live update can contain just one field. Freeze the current digest
     * until a fresh, complete snapshot identifies the assignment. */
    dl.refresh_since = now;
    dl.refreshing = true;
}

bool ota_dl_snapshot_pending(uint32_t now)
{
    return dl.refreshing && now - dl.refresh_since < 2 * OTA_DL_WAIT_MS;
}

ota_dl_action_t ota_dl_assign(const app_ota_tb_target_t *different, uint32_t now)
{
    dl.refreshing = false;
    if (dl.phase == SELECTED) return none;
    if (!different) {
        clear_transfer();
        return action("idle", false);
    }
    if (dl.phase != IDLE && dl.target.size == different->size &&
        !strcmp(dl.target.version, different->version) &&
        !strcasecmp(dl.target.sha256, different->sha256)) {
#if APP_TB_OTA_INSTALL
        if (dl.phase == RECHECK) return work(OTA_IO_SELECT);
#endif
        if (dl.phase == FINISHED) return action(dl.terminal, false);
        return start_if_ready(now);
    }
    clear_transfer();
    dl.id = dl.id >= INT32_MAX ? 1 : dl.id + 1;
    dl.target = *different;
    dl.phase = WAIT_SUB;
    dl.since = now;
    return start_if_ready(now);
}

static ota_dl_action_t finish(void)
{
    if (dl.bytes != dl.target.size) return fail("early_end");
    uint8_t digest[32];
    size_t count = 0;
    if (psa_hash_finish(&dl.hash, digest, sizeof(digest), &count) != PSA_SUCCESS ||
        count != sizeof(digest)) return fail("hash_error");
    char hex[65];
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < count; ++i) {
        hex[2*i] = digits[digest[i] >> 4];
        hex[2*i+1] = digits[digest[i] & 15];
    }
    hex[64] = 0;
    if (strcasecmp(hex, dl.target.sha256)) return fail("checksum_mismatch");
#if APP_TB_OTA_INSTALL
    return work(OTA_IO_SEAL);
#else
    dl.phase = FINISHED;
    dl.percent = 100;
    dl.terminal = "sha256_ok";
    return action(dl.terminal, false);
#endif
}

ota_dl_action_t ota_dl_input(const char *topic, const void *data, size_t len, uint32_t now)
{
    if (dl.phase != RECEIVING) return none;
    if (!strcmp(topic, OTA_DL_ERROR)) {
#if APP_TB_OTA_INSTALL
        ota_store_cancel();
#endif
        /* The platform error topic has no request id and can be followed by
         * an immediate disconnect. Never log its raw payload. */
        psa_hash_abort(&dl.hash);
        dl.phase = FINISHED;
        dl.terminal = "server_error";
        return action(dl.terminal, false);
    }
    if (dl.refreshing) return none;
    char expected[56];
    snprintf(expected, sizeof(expected), "v2/fw/response/%u/chunk/%u",
             (unsigned)dl.id, (unsigned)dl.index);
    if (strcmp(expected, topic)) return none;
    if (!len) return finish();
    uint32_t remaining = dl.target.size - dl.bytes;
    if (!data || len != (remaining < OTA_DL_BLOCK ? remaining : OTA_DL_BLOCK))
        return fail("chunk_size_error");
    if (psa_hash_update(&dl.hash, data, len) != PSA_SUCCESS) return fail("hash_error");
#if APP_TB_OTA_INSTALL
    (void)now; /* timeout starts when the flash write returns */
    return work(OTA_IO_WRITE);
#else
    return accepted(now);
#endif
}

ota_dl_action_t ota_dl_poll(uint32_t now)
{
#if APP_TB_OTA_INSTALL
    if (dl.busy || dl.phase == SELECTED) return none;
#endif
    if (dl.refreshing) {
        if (ota_dl_snapshot_pending(now)) return none;
        dl.refreshing = false;
        if (dl.phase == FINISHED) return action("metadata_timeout", false);
        return fail("metadata_timeout");
    }
    if (now - dl.since < OTA_DL_WAIT_MS) return none;
    if (dl.phase == WAIT_SUB) return fail("subscription_timeout");
    if (dl.phase != RECEIVING) return none;
    if (dl.retries >= OTA_DL_RETRIES) return fail("chunk_timeout");
    dl.since = now;
    ++dl.retries;
    return action(NULL, true);
}

#if APP_TB_OTA_INSTALL
/* The SDK serializes incoming PUBLISH callbacks. Stop/error may invalidate
 * the operation but may not free its handle or mutate its target mid-call. */
const char *ota_dl_run_io(ota_dl_action_t a, const void *data, size_t len)
{
    switch (a.io) {
    case OTA_IO_WRITE:  return ota_store_write(&dl.target, a.bytes, data, len);
    case OTA_IO_SEAL:   return ota_store_seal(&dl.target);
    case OTA_IO_SELECT: return ota_store_select(&dl.target);
    default:            return "bad_operation";
    }
}

ota_dl_action_t ota_dl_io_done(ota_dl_action_t a, const char *error, uint32_t now)
{
    dl.busy = false;
    bool cancelled = dl.cancelled;
    dl.cancelled = false;
    /* A successful boot selection is the commit point. Even if the client
     * was stopped concurrently, do not accept another image before reboot. */
    if (!error && a.io == OTA_IO_SELECT) {
        dl.phase = SELECTED;
        ota_dl_action_t result = action("boot_selected", false);
        result.reboot = true;
        return result;
    }
    if (cancelled) {
        clear_transfer();
        return none;
    }
    if (error) return fail(error);
    if (a.io == OTA_IO_WRITE) return accepted(now);
    dl.percent = 100;
    dl.phase = RECHECK;
    ota_dl_refresh(now);
    ota_dl_action_t result = action("flash_verified", false);
    result.recheck = true;
    return result;
}
#endif
