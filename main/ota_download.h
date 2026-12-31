#pragma once

#include "ota_tb.h"

#define OTA_DL_RESPONSE "v2/fw/response/+/chunk/+"
#define OTA_DL_ERROR    "v2/fw/error"
#define OTA_DL_BLOCK    2048u
#define OTA_DL_WAIT_MS  10000u
#define OTA_DL_RETRIES  3u
#define OTA_DL_STEP_PCT 5u

#ifndef APP_TB_OTA_INSTALL
#define APP_TB_OTA_INSTALL 0
#endif

#if APP_TB_OTA_INSTALL
typedef enum { OTA_IO_NONE, OTA_IO_WRITE, OTA_IO_SEAL, OTA_IO_SELECT } ota_io_t;
#endif

/* One logical request in flight. Caller serializes with the MQTT runtime
 * lock and executes the returned, self-contained action AFTER unlocking. */
typedef struct {
    const char *status;   /* static diagnostic, NULL for normal progress */
    uint32_t id, chunk, bytes, elapsed_ms;
    uint8_t percent;
    bool request, milestone;
#if APP_TB_OTA_INSTALL
    ota_io_t io;
    bool recheck, reboot;
#endif
} ota_dl_action_t;

void ota_dl_disconnect(void);
void ota_dl_subscriptions(int live, int chunks, int errors);
ota_dl_action_t ota_dl_ack(int mid, bool granted, uint32_t now);
void ota_dl_refresh(uint32_t now);
bool ota_dl_snapshot_pending(uint32_t now);
ota_dl_action_t ota_dl_assign(const app_ota_tb_target_t *different, uint32_t now);
ota_dl_action_t ota_dl_input(const char *topic, const void *data, size_t len, uint32_t now);
ota_dl_action_t ota_dl_poll(uint32_t now);

#if APP_TB_OTA_INSTALL
/* Only the serialized MQTT callback may execute this split phase.
 * Run flash work unlocked, then complete under the MQTT lock. */
const char *ota_dl_run_io(ota_dl_action_t a, const void *data, size_t len);
ota_dl_action_t ota_dl_io_done(ota_dl_action_t a, const char *error, uint32_t now);
#endif
