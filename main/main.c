#include <stdbool.h>

#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_wifi.h"
#include "nvs_flash.h"

#include "bootstrap.h"
#include "bt.h"
#include "cmd.h"
#include "config.h"
#include "config_apply.h"
#include "data_pipe.h"
#include "diag.h"
#include "mqtt.h"
#include "operation.h"
#include "ota_transaction.h"
#include "ota.h"
#include "state.h"
#include "uart.h"
#include "wifi.h"

static const char *TAG = "iothub";

app_config_t s_config;

/* 归因用：分别记录 total heap 与 internal 8-bit 的 free/largest。ESP32 无 PSRAM
 * 时两组通常相同，但保留口径，避免以后引入其他内存能力时混淆。 */
static void app_log_mem_phase(const char *phase)
{
    ESP_LOGI(TAG,
             "mem %-18s total_free=%u internal_free=%u internal_largest=%u total_largest=%u",
             phase,
             (unsigned)esp_get_free_heap_size(),
             (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT),
             (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT),
             (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_DEFAULT));
}

void app_main(void)
{
    esp_err_t err;

    esp_log_level_set("uart", ESP_LOG_DEBUG);
    esp_log_level_set("mqtt", ESP_LOG_DEBUG);
    ESP_LOGI(TAG, "[boot-1] app_uart_init");
    app_uart_init();

    ESP_LOGI(TAG, "[boot-3] nvs_flash_init");
    err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_LOGW(TAG, "[boot-3a] erasing NVS and reinit");
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);
    {
        esp_err_t storage_err = esp_wifi_set_storage(WIFI_STORAGE_RAM);
        if (storage_err != ESP_OK && storage_err != ESP_ERR_WIFI_NOT_INIT) {
            ESP_LOGW(TAG, "[boot-3b] pre-set wifi storage RAM failed: %s", esp_err_to_name(storage_err));
        }
    }

    ESP_LOGI(TAG, "[boot-4] app_bootstrap_load_config");
    app_bootstrap_load_config();
#if APP_TB_OTA_INSTALL
    ota_tx_boot();
#endif
    bool services_ready = true;
    ESP_LOGI(TAG, "[boot-4a] config_apply_init");
    config_apply_init();
    /* BLE 在转发任务之前启动，先恢复路由及串口独占策略。 */
    (void)config_apply_domain_apply(CFG_DOMAIN_DATAPIPE);
    ESP_LOGI(TAG, "[boot-4a1] app_cmd_net_job_init");
    ESP_ERROR_CHECK(app_cmd_net_job_init());
    ESP_LOGI(TAG, "[boot-4a2] app_operation_init");
    if (app_operation_init() != ESP_OK) {
        services_ready = false;
        ESP_LOGW(TAG, "operation table init skipped");
    }

    /* BLE 是 Web/SoftAP 删除后的唯一本地管理通道：先收敛为 peripheral，
     * 并在 Wi-Fi/OTA/HTTP 之前启动，Wi-Fi 初始化失败不影响 BLE。 */
    ESP_LOGI(TAG, "[boot-4b] app_config_force_ble_peripheral");
    app_config_force_ble_peripheral();
    ESP_LOGI(TAG, "[boot-4c] app_bt_release_unused_memory");
    app_bt_release_unused_memory();
    ESP_LOGI(TAG, "[boot-4d] app_bt_apply_config (always-on peripheral)");
    if (app_bt_apply_config() != ESP_OK) {
        services_ready = false;
        char bt_last_error[64];
        app_bt_get_status(NULL, bt_last_error, sizeof(bt_last_error));
        ESP_LOGW(TAG, "Bluetooth init failed (last_error=%s)", bt_last_error);
    }
    app_log_mem_phase("after_ble");

    ESP_LOGI(TAG, "[boot-5] app_configure_gpio");
    app_configure_gpio();
    ESP_LOGI(TAG, "[boot-7] app_start_wifi");
    app_start_wifi();
    app_log_mem_phase("after_wifi");

    ESP_LOGI(TAG, "[boot-9] app_uart_apply_config");
    if (app_uart_apply_config() != ESP_OK) {
        services_ready = false;
        ESP_LOGW(TAG, "UART init skipped");
    }
    /* 数据面:UART1 / BLE / MQTT 三边透传(BLE 端口由 transport_ble 注册,
     * MQTT 端口由 app_mqtt_start 注册;路由来自 NVS data_route_* 字段,1.3-07) */
    ESP_LOGI(TAG, "[boot-9b] data_pipe (uart1 / ble / mqtt)");
    if (data_pipe_init() == ESP_OK) {
        if (data_pipe_register_port(DATA_PORT_UART1, app_uart_dataplane_write, NULL) != ESP_OK)
            services_ready = false;
        data_pipe_set_enabled(true);
    } else {
        services_ready = false;
        ESP_LOGW(TAG, "data_pipe init failed; passthrough disabled");
    }
    ESP_LOGI(TAG, "[boot-10] app_mqtt_start");
    if (app_mqtt_start() != ESP_OK) {
        services_ready = false;
        ESP_LOGW(TAG, "MQTT init skipped");
    }
    ESP_LOGI(TAG, "[boot-11] app_factory_reset_start_task");
    if (app_factory_reset_start_task() != ESP_OK) {
        ESP_LOGW(TAG, "Factory reset button task init skipped");
    }
    ESP_LOGI(TAG, "[boot-13] app_ota_confirm_running_image");
#if APP_TB_OTA_INSTALL
    ota_tx_services_ready(services_ready);
#else
    (void)services_ready;
#endif
    app_ota_confirm_running_image();
    /* 诊断:堆水位 + AP/STA 信道 + AP 客户端数,启动即打一行,之后每 30s 一行 */
    ESP_LOGI(TAG, "[boot-13b] app_diag_start");
    if (app_diag_start() != ESP_OK) {
        ESP_LOGW(TAG, "Diagnostics task init skipped");
    }
    app_log_mem_phase("after_diag");

    ESP_LOGI(TAG, "iothub phase-4 ready: mode=%s, STA SSID='%s' (BLE-only management)",
             app_network_mode_to_string(s_config.net_mode),
             s_config.sta_ssid);

#ifdef APP_OPERATION_SELFTEST
    ESP_LOGI(TAG, "[boot-14] operation selftest");
    app_operation_selftest_start();
#endif
#ifdef APP_OPERATION_LIFECYCLE_TEST
    ESP_LOGI(TAG, "[boot-14b] operation worker lifecycle test");
    app_operation_lifecycle_test_start();
#endif
}
