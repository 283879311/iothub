#pragma once

#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"
#include "constants.h"
#include "runtime.h"

/* GPIO 输出上电策略(每路独立;固定策略优先级最高,状态记忆才读写上次状态) */
#define APP_GPIO_POWER_FIXED_OFF 0
#define APP_GPIO_POWER_FIXED_ON  1
#define APP_GPIO_POWER_RESTORE   2

typedef struct {
    char ssid[33];
    char password[65];
} app_wifi_profile_t;

typedef struct {
    uint32_t magic;
    uint16_t version;
    uint8_t relay_active_high;
    uint8_t led_active_high;
    uint8_t input_active_low;
    /* 旧版输出状态字段(已废弃):输出状态改由 state.c 的 app_io_state_t 管理,
     * 仅保留在结构体中占位以维持 blob 布局;不再被命令层/配置表使用。 */
    uint8_t relay_on;
    uint8_t led_on;
    uint8_t bt_mode;
    uint8_t net_mode;
    uint8_t mqtt_use_tls;
    uint8_t uart_parity_mode;
    uint8_t uart_data_bits;
    uint8_t uart_stop_bits;
    uint16_t mqtt_port;
    uint32_t uart_baudrate;
    /* AP runtime/schema removed (BLE/serial rescue only). These bytes stay in
     * the same positions to keep the v11 NVS blob layout compatible with old
     * devices; they are never exposed or used. app_config_scrub_legacy_ap()
     * zeros and persists them after load. */
    char reserved_ap_ssid[33];
    char reserved_ap_password[65];
    char sta_ssid[33];
    char sta_password[65];
    char bt_device_name[33];
    char mqtt_backend[16];
    char mqtt_host[64];
    char mqtt_token[128];
    /* v7 新增,追加在末尾:v6 blob 是 v7 的字节前缀,迁移按前缀保留 */
    char auth_username[33];
    uint8_t auth_pass_salt[16];
    uint8_t auth_pass_hash[32];
    /* v8 新增,追加在末尾(同上:v7 blob 是 v8 的字节前缀):
     * 蓝牙角色(权威字段) —— 0=off / 1=peripheral(从) / 2=central(主)。
     * 旧 v7 的 bt_mode 保留为兼容字段(0=off,1=ble),迁移时用于推导 bt_role。 */
    uint8_t bt_role;

    /* v9 新增:STA 静态 IP 配置(追加在末尾,v8 blob 是 v9 的字节前缀) */
    uint8_t sta_use_static;        /* 0=DHCP,1=静态 IP */
    char sta_static_ip[16];
    char sta_static_gateway[16];
    char sta_static_netmask[16];
    char sta_static_dns1[16];
    char sta_static_dns2[16];

    /* v10 新增(1.3-07):数据面三边路由位图(每端口的目的掩码,见 data_pipe.h)。
     * 默认:UART1→BLE、BLE→UART1|MQTT(上行)、MQTT→BLE(下行)。 */
    uint32_t data_route_uart1;
    uint32_t data_route_ble;
    uint32_t data_route_mqtt;

    /* v11 新增:输出上电策略(追加在末尾,v10 blob 是 v11 的字节前缀)。
     * 0=固定关闭 / 1=固定开启 / 2=状态记忆(仅该策略写 NVS 上次状态) */
    uint8_t relay_power_policy;
    uint8_t led_power_policy;
} app_config_t;

void app_config_set_defaults(app_config_t *config);
/* 产品基线：BLE 始终为 Peripheral；旧 off/central 配置收敛并持久化。 */
void app_config_force_ble_peripheral(void);
esp_err_t app_config_save(const app_config_t *config);
void app_config_load(app_config_t *config);
/* Zero the legacy AP bytes retained in the v11 layout; returns true if changed
 * so the caller can persist the cleanup. Old NVS blobs keep their byte layout. */
bool app_config_scrub_legacy_ap(app_config_t *config);
esp_err_t app_config_load_wifi_profiles(app_wifi_profile_t *profiles, size_t max_profiles, size_t *profile_count);
/* Caller owns the configuration transaction. Empty and missing are distinct. */
esp_err_t app_config_wifi_profile_password(const char *ssid, char *out, size_t capacity);
esp_err_t app_config_save_wifi_profile(const char *ssid, const char *password);
esp_err_t app_config_delete_wifi_profile(const char *ssid);
/* Factory-reset only: explicit full-clear semantics. Ordinary deletion must
 * use app_config_delete_wifi_profile(), which preserves at least one profile. */
esp_err_t app_config_factory_clear_wifi_profiles(void);

/* G2：主配置 + Wi-Fi profile 的旧快照。保存/恢复完成后需 discard。 */
esp_err_t app_config_snapshot_save(void);
esp_err_t app_config_snapshot_restore(void);
void app_config_snapshot_discard(void);

/* GPIO 输出上次状态(仅"状态记忆"策略使用):
 * 独立 NVS 键,不随主配置 blob 写入;读失败返回 false(调用方回退安全关闭)。 */
bool app_config_load_output_last(bool relay, bool *on);
esp_err_t app_config_save_output_last(bool relay, bool on);
void app_config_clear_output_last(void);

void app_config_lock(void);
void app_config_unlock(void);
void app_wifi_runtime_lock(void);
void app_wifi_runtime_unlock(void);

/* 运行期网络配置状态(static/dhcp/fallback/offline...):持久静态被运行期
 * 救援降级时,客户端可据此提示"救援网络、配置未生效"。 */
app_net_cfg_state_t app_wifi_get_cfg_state(void);
const char *app_wifi_cfg_state_name_public(app_net_cfg_state_t state);
void app_wifi_profiles_lock(void);
void app_wifi_profiles_unlock(void);
