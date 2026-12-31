#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "cJSON.h"

#define APP_OTA_TB_TITLE "iothub-esp32"
#define APP_OTA_TB_QUERY "{\"sharedKeys\":\"fw_title,fw_version,fw_size,fw_checksum,fw_checksum_algorithm,fw_url\"}"

/* Only a coherent shared-attribute response can produce a candidate. No
 * data here grants permission to download, write or select a partition. */
typedef struct {
    char version[32];  /* esp_app_desc_t.version */
    uint32_t size;
    char sha256[65];
} app_ota_tb_target_t;

typedef enum {
    OTA_TB_UNASSIGNED,
    OTA_TB_INVALID,
    OTA_TB_EXTERNAL_URL,
    OTA_TB_WRONG_PRODUCT,
    OTA_TB_SIZE_ERROR,
    OTA_TB_BAD_CHECKSUM,
    OTA_TB_CURRENT,
    OTA_TB_DIFFERENT,
} app_ota_tb_result_t;

bool app_ota_tb_changed(const cJSON *live);
bool app_ota_tb_add_current(cJSON *telemetry, const char *version);
app_ota_tb_result_t app_ota_tb_parse(const cJSON *response, const char *running,
                                     size_t capacity, app_ota_tb_target_t *target);
const char *app_ota_tb_status(app_ota_tb_result_t result);
