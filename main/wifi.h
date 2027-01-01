#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "esp_netif.h"

#include "runtime.h"

extern wifi_runtime_t s_wifi;

const char *app_network_mode_to_string(uint8_t mode);
uint8_t app_network_mode_from_string(const char *mode);
bool app_network_mode_has_sta(uint8_t mode);
esp_err_t app_wifi_perform_scan(void);
/* BLE/串口维护命令扫描:暂停自动重连、等待当前 connect task、独占扫描。 */
esp_err_t app_wifi_perform_scan_command(void);
void app_wifi_restart_task(void *arg);
bool app_wifi_schedule_restart(void);
bool app_wifi_user_reconnect(void);
/* WIFI-OP-RESOURCE-RACE:cleanup 请求(所有权状态机);false = CLEANUP_FAILED/唤醒失败 */
bool app_wifi_cleanup_request(const char *op_id);
/* network.scan:owner 忙与扫描节流 busy 区分(P3);owner_busy 输出可为 NULL */
esp_err_t app_wifi_perform_scan_command_ex(bool *owner_busy);
/* B5(第三轮):活动 operation 登记——scheduled/refused/task run 日志的 op 字段;
 * clear 按 id 匹配,旧 operation 终态不会误清新 operation 的 ID */
void app_wifi_set_active_operation(const char *op_id);
void app_wifi_clear_active_operation(const char *op_id);
/* 监控:cleanup 看门狗/事件旁路 pending 的接续(monitor 1s 节拍调用) */
void app_wifi_owner_monitor_tick(void);
void app_start_wifi(void);

bool app_wifi_scan_record_at(uint16_t index,
                             const char **ssid_out,
                             int8_t *rssi_out,
                             uint8_t *authmode_out);

/* 扫描记录里的 BSSID(格式 aa:bb:cc:dd:ee:ff)——用于判定"是不是同一台 AP"(1.3-21) */
bool app_wifi_scan_record_bssid(uint16_t index, char *out, size_t out_size);

void app_wifi_mark_profiles_dirty(void);
void app_wifi_sta_config_updated(void);

/* DEF-NET-001:当前链路代次(GOT_IP/断链各 +1;netcheck 结论按代次绑定) */
uint32_t app_wifi_link_generation(void);
/* DEF-NET-001 选 B:试用路径启动的验证代次(0=无);worker 读快照的代次依据 */
uint32_t app_wifi_trial_verify_gen(void);

/* 试连验证(1.3-37):临时换候选 SSID/口令真连一次,出结果后无条件恢复旧配置 */
typedef enum {
    APP_WIFI_TRY_OK = 0,          /* STA_CONNECTED:口令正确 */
    APP_WIFI_TRY_WRONG_PASSWORD,  /* reason 15/202/2:4WAY 握手/认证失败 */
    APP_WIFI_TRY_AP_NOT_FOUND,    /* 扫描未见该 SSID,或 reason 201/203 */
    APP_WIFI_TRY_CONNECT_FAILED,  /* 其余失败 */
    APP_WIFI_TRY_TIMEOUT,         /* 等待超时 */
    APP_WIFI_TRY_BUSY,            /* 自动重连/试连进行中 */
    APP_WIFI_TRY_CANCELLED,       /* 操作取消 */
    APP_WIFI_TRY_INVALID_ARG,
    APP_WIFI_TRY_SCAN_FAILED,     /* P1-10:预扫描两次失败,未进入连接(勿伪装成 connect_failed) */
    APP_WIFI_TRY_CONFIG_OFFLINE,  /* M1 R9:离线门控,入口拒绝,未进入候选生命周期 */
    APP_WIFI_TRY_IP_CONFLICT,
    APP_WIFI_TRY_CLEANUP_FAILED,  /* WIFI-OP-RESOURCE-RACE:CLEANUP_FAILED 粘性,拒绝新 op */
} app_wifi_try_result_t;

typedef struct {
    uint32_t gen;
    bool associated;
    bool has_ip;
} app_wifi_trial_info_t;
app_wifi_try_result_t app_wifi_try_candidate(const char *ssid, const char *password,
                                             uint32_t timeout_ms, bool wifi_only,
                                             app_wifi_trial_info_t *info);
app_wifi_try_result_t app_wifi_try_connect(const char *ssid, const char *password,
                                           uint32_t timeout_ms);
/* G2 候选：必须等待候选获得 IP 才返回 APP_WIFI_TRY_OK。 */
app_wifi_try_result_t app_wifi_try_connect_ip(const char *ssid, const char *password,
                                              uint32_t timeout_ms);
/* 请求取消正在进行的 tryconnect；true 表示当时有活动试连。 */
bool app_wifi_try_cancel(void);

#ifdef APP_WIFI_FAULT_INJECT
/* M1 测试构建专用(默认 OFF,与 APP_C1_TEST_HOOKS 独立):
 * action: "apply_fail"(stage,count,err) / "stop_fail"(count) /
 *         "connect_hold"(timeout_ms) / "connect_release" /
 *         "force_offline" / "status" / "clear"。
 * 仅注入故障,不改变正常路径行为;正式构建不编译。 */
esp_err_t app_wifi_test_hook(const char *action, const char *stage,
                             int count, int timeout_ms);
#endif

#ifdef APP_C1_TEST_HOOKS
/* 实验构建专用：注入 Wi-Fi 事件，验证 tryconnect 事件归属边界。
 * kind: "connected" / "disconnected" / "got_ip"; 正式构建不编译。 */
esp_err_t app_wifi_test_inject_event(const char *kind, const char *ssid,
                                     const char *bssid, int reason);
#endif
