#pragma once
#include "esp_app_desc.h"
#include "esp_err.h"
#include <stddef.h>
#define OTA_WITH_SEQUENTIAL_WRITES 0xfffffffeu
#define CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE 1
typedef uint32_t esp_ota_handle_t;
enum {ESP_PARTITION_TYPE_APP, ESP_PARTITION_SUBTYPE_APP_OTA_0=16, ESP_PARTITION_SUBTYPE_APP_OTA_1};
typedef enum {ESP_OTA_IMG_UNDEFINED, ESP_OTA_IMG_VALID, ESP_OTA_IMG_PENDING_VERIFY} esp_ota_img_states_t;
typedef struct {uint32_t type, subtype, address, size;} esp_partition_t;
const esp_partition_t *esp_ota_get_running_partition(void);
const esp_partition_t *esp_ota_get_boot_partition(void);
const esp_partition_t *esp_ota_get_next_update_partition(const esp_partition_t *);
esp_err_t esp_ota_get_state_partition(const esp_partition_t *, esp_ota_img_states_t *);
esp_err_t esp_ota_begin(const esp_partition_t *, size_t, esp_ota_handle_t *);
esp_err_t esp_ota_write(esp_ota_handle_t, const void *, size_t);
esp_err_t esp_ota_abort(esp_ota_handle_t);
esp_err_t esp_ota_end(esp_ota_handle_t);
esp_err_t esp_ota_get_partition_description(const esp_partition_t *, esp_app_desc_t *);
esp_err_t esp_ota_set_boot_partition(const esp_partition_t *);
esp_err_t esp_ota_mark_app_valid_cancel_rollback(void);
esp_err_t esp_ota_mark_app_invalid_rollback_and_reboot(void);
esp_err_t esp_partition_read(const esp_partition_t *, size_t, void *, size_t);
