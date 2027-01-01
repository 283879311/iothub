#include <stdio.h>
#include <string.h>

#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_netif_defaults.h"
#include "esp_netif_net_stack.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "esp_wifi_default.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/def.h"
#include "lwip/etharp.h"
#include "lwip/ip4_addr.h"

#include "common.h"
#include "config.h"
#include "identity.h"
#include "ip_conflict.h"
#include "bt_gatts.h"
#include "netcheck.h"
#include "netcheck_policy.h"
#include "sta_dns_plan.h"
#include "wifi.h"
#include "wifi_op_owner.h"

static const char *TAG = "wifi";
/* R-SCAN-3(2026-11-08):非阻塞扫描的完成信号——SCAN_DONE 事件 give,
 * perform_scan_impl 有界等待;超时 esp_wifi_scan_stop() 释放射频。
 * 背景:2026-11-08 09:35 事故——共存饿死扫描 + block=true + portMAX_DELAY
 * 锁 = 命令分发任务永久卡死(设备"能广播能 MQTT 但 APP 无响应")。 */
static SemaphoreHandle_t s_scan_done_sem;
static StaticSemaphore_t s_scan_done_sem_buf;
/* 同一 profile 断线后先直连重试的次数,超过才拉黑换下一个 profile。
 * 取 3 避免边缘 AP 一次抖动就永久跳走;总时长仍受 90s 启动窗口约束。 */
static const uint8_t APP_WIFI_STA_RETRY_LIMIT = 3;
static const int64_t APP_WIFI_STA_STARTUP_TIMEOUT_MS = 90000;
static const int64_t APP_WIFI_STA_STARTUP_RETRY_INTERVAL_MS = 1000;
/* 运行时断网兜底(死点修复,2026-10-27):启动窗口外断网后,原实现只由断连事件驱动
 * —— 直连重试 3 次 + attempted_mask 把已存 profile 各试一次;mask 试满的那轮
 * "no untried saved AP left" 不发起连接,也就不再产生断连事件,链条永久终止,
 * AP 恢复后无人再去扫。本监视器在启动窗口外周期重试:每轮先 fast path 试正式
 * SSID 再扫描选最优未试 profile(mask 每轮清零),节拍 5/10/30/60s 封顶 ——
 * 60s 档每轮 2-3s scan 的占空比约 4%,对 BLE 通知时序无感。 */
static const int64_t APP_WIFI_RUNTIME_RETRY_BACKOFF_MS[] = {5000, 10000, 30000, 60000};
#define APP_WIFI_RUNTIME_RETRY_STEPS \
    (sizeof(APP_WIFI_RUNTIME_RETRY_BACKOFF_MS) / sizeof(APP_WIFI_RUNTIME_RETRY_BACKOFF_MS[0]))
/* BLE 连接期间仅单主网或静态绑定使用低频直连。DHCP 多网沿用完整退避。 */
static const int64_t APP_WIFI_BLE_FAST_RETRY_MS = 120000;
/* D1 看门狗:同步 esp_wifi_connect() 失败/扫描失败可能留下
 * s_wifi_sta_connecting=true 且没有后续断连事件;monitor 两个分支都要求
 * 该标志为 false,一次踩中会永久停止调度。30s 远大于正常关联(实测最慢
 * ~15s),超时强制清零并立即重排。 */
static const int64_t APP_WIFI_CONNECT_STUCK_TIMEOUT_MS = 30000;
/* M1 离线 quiesce(设计稿 §3.6 R3.1/§10.2-7):总等待上限由调用方传入(默认 1000ms),
 * 200ms 告警阈值为内部常量 —— 超限绝不执行 esp_wifi_stop(),宁可暂时
 * 不停止 Wi-Fi,也不让 stop 与 connect 并发。 */
#define APP_WIFI_QUIESCE_WARN_MS 200
static const int64_t APP_WIFI_QUIESCE_LIMIT_DEFAULT_MS = 1000;
static int64_t s_wifi_connecting_since_ms = 0;
/* DEF-NET-001 选 B:试用路径 GOT_IP 处启动的 netcheck 代次(0=无);
 * worker 据此读按代次归档的终局快照,不读 live 状态 */
static uint32_t s_trial_verify_gen = 0;
static int64_t s_wifi_ble_fast_retry_at_ms = 0; /* 0=尚未排定 */
static uint32_t s_wifi_ble_fast_cycle = 0;      /* 日志关联 */
static bool s_wifi_ble_was_connected = false;   /* 连接态跳变时重置计时 */
/* BLE 连接期间跳轮:用户在场走 BLE 救援/配网,后台扫描只会争射频;
 * 跳轮不推进退避档位,断开后从暂停档继续(不重置回 5s)。 */
static int64_t s_wifi_rt_retry_at_ms = 0;   /* 下次允许发起的时刻;0=立即 */
static uint8_t s_wifi_rt_retry_step = 0;    /* 当前退避档(0..STEPS-1,封顶后不再升) */
static uint32_t s_wifi_rt_retry_cycle = 0;  /* 已发起轮次(日志关联用),拿到 IP 清零 */
/* 只在启动窗口关闭后启用:监视器首 tick 可能早于窗口开启,不设门会在启动期抢跑。
 * 窗口关闭(拿到 IP 或启动失败)即置位,此后设备生命周期内常驻。 */
static bool s_wifi_rt_armed = false;
/* STA 关联的最低可接受安全模式(1.3-04 实测):原实现按"口令 >= 8 位"设 WIFI_AUTH_WPA2_PSK,
 * 会拒连安全模式判定低于 WPA2 的上游(WPA-only / 部分混模路由器),报 reason=210
 * (NO_AP_FOUND_W_COMPATIBLE_SECURITY:找到了 AP 但安全模式与阈值不兼容)。
 * 阈值只作"最低可接受"用,WPA_PSK 已足以挡住开放/弱加密 AP;量产若需收紧改此一处即可。 */
#define APP_WIFI_STA_AUTHMODE_MIN WIFI_AUTH_WPA_PSK

/* ===== A7/A8 连接许可与操作所有权原语(定义集中在文件头,供早期函数使用) ===== */
/* A7:危险段(esp_wifi_stop/配置写入)连接许可封锁,begin 拒绝条件含本标志。
 * A8:释放点改为 STA_START 处理器(apply_cfg 只在危险段前置位,事件里清)。 */
static bool s_wifi_apply_hold = false;

/* WIFI-OP-RESOURCE-RACE(2026-11-12):STA 操作所有权。
 * 六值 owner + TRYX 等待者位 + cleanup 请求位,纯状态机在 wifi_op_owner.*;
 * 全部由 s_tryconnect_mux 保护(claim/release/移交同一临界区)。 */
static app_wifi_owner_state_t s_wifi_owner = {
    .owner = APP_WIFI_OWNER_NONE,
    .tryx_waiting = false,
    .cleanup_requested = false,
};
/* restart 任务请求种类与 op_id(cleanup 日志/判定用) */
typedef enum {
    APP_WIFI_RESTART_APPLY = 0,
    APP_WIFI_RESTART_CLEANUP,
} app_wifi_restart_kind_t;
static app_wifi_restart_kind_t s_wifi_restart_kind = APP_WIFI_RESTART_APPLY;
static char s_wifi_restart_op_id[24];
static int64_t s_wifi_cleanup_started_ms = 0;
/* P2:拒绝日志限流(caller+reason 变化或 ≥2s 才打印) */
static int64_t s_owner_log_last_ms = 0;
static char s_owner_log_last_key[64];
/* C2-fencing(第三轮):watchdog 只请求中止;CLEANUP_FAILED 转换由 restart 任务
 * 在 apply_cfg 返回后的安全点自转换——monitor 永不夺权。 */
static volatile bool s_wifi_cleanup_abort = false;
/* B5(第三轮):活动 operation id——scheduled/refused/task run 日志的 op 字段来源;
 * cmd.c 在 run 开始写入、终态清空(按 id 匹配清除,防旧终态误清新 op)。 */
static char s_wifi_active_op_id[24];
/* WIFI-OP-RESOURCE-RACE C3:事件旁路被拒后的接续状态 */
static volatile bool s_wifi_pmf_required_pending = false;
static volatile bool s_wifi_pmf_force_required = false;
static int64_t s_wifi_cleanup_last_nudge_ms = 0;
#define APP_WIFI_TRYX_WAIT_MS 12000

/* A8:apply 等待自己发起的 STA_START —— 事件处理器在置位期间负责释放
 * 门控/hold、开启动窗口,并置位事件位;apply 侧有界等待,超时按失败处理。 */
static bool s_wifi_apply_await_start = false;
static uint32_t s_wifi_apply_start_gen = 0;
/* A8-修正2:两阶段完成状态 ——
 * consumed_gen: 处理器已消费本次 await(事件已到);
 * completed_gen: 启动窗口+首次调度已完成(处理器尾部);
 * apply 只有在 completed_gen 匹配时才把本次 start 视为完成。 */
static uint32_t s_wifi_apply_start_consumed_gen = 0;
static uint32_t s_wifi_apply_start_completed_gen = 0;
/* P1:被状态探测收尾过的代号。该代的 STA_START 事后到达时只记录、
 * 不再开窗口/调度连接 —— 否则会打断探测路径刚建立的链路。 */
static uint32_t s_wifi_probe_completed_gen = 0;
#define APP_WIFI_START_EVENT_BIT BIT0
/* P1(静态 re-apply 观察项,2026-11-05):原实现是"等 STA_START 事件 2s"。
 * 设备实测运行期 re-apply 4/4 在 2s 内收不到事件(迟到约 2.4s 或丢失),
 * P0 靠候选重试兜底。现改为:事件仍作加速信号,但等待窗口内每 100ms
 * 探测一次"驱动是否已 start",命中即按 STA_START 同一完成序列收尾。 */
#define APP_WIFI_START_PROBE_TOTAL_MS 4000
#define APP_WIFI_START_PROBE_INTERVAL_MS 100
static EventGroupHandle_t s_wifi_start_events = NULL;
static StaticEventGroup_t s_wifi_start_events_buf;

/* 前向声明:该函数定义在断连原因码表附近(约 800 行),而连接路径(约 600 行)先用到它 */
static const char *app_wifi_auth_name(uint8_t auth);
static void app_wifi_log_sta_cfg(const char *where, const wifi_config_t *cfg);
static esp_err_t app_wifi_retry_with_pmf_required(void);

/* ===== M1 启动安全(设计稿 静态IP_M1启动安全设计稿_2026-11-03.md §3)=====
 * 定义分散在原 apply/static 配置区与恢复链区;先集中声明,调用点遍布本文件。 */
static esp_err_t app_configure_sta_static_ip(const app_wifi_apply_cfg_t *cfg,
                                             app_wifi_apply_stage_t *stage_out);
static esp_err_t app_wifi_apply_cfg(const app_wifi_apply_cfg_t *cfg,
                                    app_wifi_apply_stage_t *stage_out);


static void app_wifi_build_cfg_from_config(app_wifi_apply_cfg_t *out);
static void app_wifi_lkg_capture(const app_wifi_apply_cfg_t *cfg);
static bool app_wifi_lkg_equals(const app_wifi_apply_cfg_t *cfg);
static bool app_wifi_connect_blocked(void);
static int64_t app_wifi_now_ms(void);
static bool app_wifi_restart_wake(void);
static bool app_wifi_schedule_connect_task(TickType_t delay_ticks, const char *caller);
static bool app_wifi_connect_begin(const char *path);
static void app_wifi_connect_end(const char *path);
static bool app_wifi_wait_connect_inflight(int64_t limit_ms, bool recovery);
static bool app_wifi_tryconnect_entry_blocked(void);
static void app_wifi_apply_hold_clear(void);
static void app_wifi_offline_gate_clear_if_set(void);
static bool app_wifi_op_claim_apply(uint32_t wait_ms);
static void app_wifi_op_release_apply(void);
static bool app_wifi_recover_quiesce(void);
static void app_wifi_enter_offline(void);
static void app_wifi_recover_from_apply_failure(const app_wifi_apply_cfg_t *failed);
static void app_wifi_boot_apply_or_recover(void);
static void app_wifi_set_cfg_state(app_net_cfg_state_t state);
static void app_wifi_record_apply_failure(app_wifi_apply_stage_t stage, esp_err_t err,
                                          bool static_mode);
#ifdef APP_WIFI_FAULT_INJECT
typedef struct {
    bool active;
    app_wifi_apply_stage_t fail_stage;
    int fail_count;
    int stop_fail_count;
    bool hold_armed;
    bool hold_release;
    bool hold_claimed;
    uint32_t hold_gen;
    int hold_timeout_ms;
    uint32_t hold_seq;
    int restart_wake_fail;      /* S6：一次性 restart_wake 失败注入（R4 用） */
    int cleanup_hold_ms;        /* S6：R6 用——cleanup 入口有界阻塞，逼出 watchdog 窗口 */
} app_wifi_test_hook_t;
static app_wifi_test_hook_t s_wifi_hook;
static portMUX_TYPE s_wifi_hook_mux = portMUX_INITIALIZER_UNLOCKED;
static bool app_wifi_test_take_failure(app_wifi_apply_stage_t stage);
static bool app_wifi_test_take_stop_failure(void);
static void app_wifi_test_connect_hold_wait(const char *path);
#endif

/* 210(NO_AP_FOUND_W_COMPAT_SECURITY)兜底:首轮 required=false,失败后带 required=true 只重试一次 */
static bool s_wifi_pmf_required_tried = false;

/* 试连验证状态(1.3-37):tryconnect 从取得 ownership 到 teardown 完成,
 * 独占 Wi-Fi 连接操作; 只有明确归属当前候选的事件才能修改结果。
 * 旧链路清理/预扫描窗口/候选连接窗口必须由 phase 明确分开。 */
typedef enum {
    APP_WIFI_TRY_PHASE_IDLE = 0,
    APP_WIFI_TRY_PHASE_PRE_SCAN,
    APP_WIFI_TRY_PHASE_CLEANUP_OLD,
    APP_WIFI_TRY_PHASE_WAIT_OLD_DISCONNECT,
    APP_WIFI_TRY_PHASE_CANDIDATE_STARTING,
    APP_WIFI_TRY_PHASE_CANDIDATE_CONNECTING,
    APP_WIFI_TRY_PHASE_DONE,
} app_wifi_try_phase_t;

typedef enum {
    APP_WIFI_TRY_MATCH_OLD = 0,
    APP_WIFI_TRY_MATCH_CANDIDATE,
    APP_WIFI_TRY_MATCH_UNKNOWN,
} app_wifi_try_match_t;

static bool s_tryconnect_active = false;
static app_wifi_try_phase_t s_tryconnect_phase = APP_WIFI_TRY_PHASE_IDLE;
static bool s_tryconnect_cancel_requested = false;
static bool s_tryconnect_require_ip = false;
static bool s_tryconnect_wifi_only;
static bool s_tryconnect_associated;
static app_wifi_try_result_t s_tryconnect_result = APP_WIFI_TRY_TIMEOUT;
static char s_tryconnect_candidate_ssid[33] = {0};
static uint8_t s_tryconnect_candidate_ssid_len = 0;
static uint8_t s_tryconnect_candidate_bssid[6] = {0};
static bool s_tryconnect_candidate_bssid_valid = false;
static EventGroupHandle_t s_tryconnect_events = NULL;
static StaticEventGroup_t s_tryconnect_events_buf;
static portMUX_TYPE s_tryconnect_mux = portMUX_INITIALIZER_UNLOCKED;
#define APP_WIFI_TRY_DONE_BIT   BIT0
#define APP_WIFI_TRY_OLD_DISC_BIT BIT1

#ifdef APP_C1_TEST_HOOKS
static bool s_wifi_test_got_ip_query_fail = false;
static bool s_wifi_test_ignore_candidate_disc = false;
#endif

static void app_wifi_tryconnect_state_lock(void)
{
    portENTER_CRITICAL(&s_tryconnect_mux);
}

static void app_wifi_tryconnect_state_unlock(void)
{
    portEXIT_CRITICAL(&s_tryconnect_mux);
}

/* ---- WIFI-OP-RESOURCE-RACE owner 原语（纯迁移见 wifi_op_owner.c） ---- */

/* S6-OWNER-STUCK 修复：把 handover 记账收进锁内统一出口。
 * 背景（2026-11-15 现场缺陷）：原记账只在 app_wifi_owner_step_ev() 里做，
 * 而 app_wifi_tryconnect_release() 直接调用本函数（step_locked）→ owner 已
 * 迁到 CLEANUP，但 s_wifi_restart_kind 仍是 APPLY、s_wifi_cleanup_started_ms
 * 仍为 0：restart 任务走 APPLY 分支、monitor 看门狗因时间戳为 0 失效，
 * 结果是 owner 永久粘滞 CLEANUP（现场实测 3.5h 无任何转移）。
 * 现在：所有调用者（含 step_ev）都自动获得记账，纯状态机 wifi_op_owner.c
 * 仍然保持无副作用。 */
static void app_wifi_cleanup_handover_account_locked(app_wifi_owner_act_t act)
{
    if (act == APP_WIFI_OWNER_ACT_NOTIFY || act == APP_WIFI_OWNER_ACT_HANDOVER) {
        if (s_wifi_restart_kind != APP_WIFI_RESTART_CLEANUP) {
            s_wifi_restart_kind = APP_WIFI_RESTART_CLEANUP;
        }
        if (s_wifi_cleanup_started_ms == 0) {
            s_wifi_cleanup_started_ms = app_wifi_now_ms();
        }
        return;
    }
    /* 终态统一清理：DONE/FAIL 后不再保留 cleanup 记账（避免看门狗误触发） */
    if (act == APP_WIFI_OWNER_ACT_NONE &&
        s_wifi_owner.owner != APP_WIFI_OWNER_CLEANUP &&
        s_wifi_restart_kind == APP_WIFI_RESTART_CLEANUP) {
        s_wifi_restart_kind = APP_WIFI_RESTART_APPLY;
        s_wifi_cleanup_started_ms = 0;
    }
}

static app_wifi_owner_act_t app_wifi_owner_step_locked(app_wifi_owner_ev_t ev,
                                                       app_wifi_owner_t *from_out)
{
    app_wifi_owner_t from = s_wifi_owner.owner;
    app_wifi_owner_step_t r = app_wifi_owner_step(&s_wifi_owner, ev);

    s_wifi_owner = r.state;
    app_wifi_cleanup_handover_account_locked(r.action);
    if (from_out != NULL) {
        *from_out = from;
    }
    return r.action;
}

/* M3(评审):waiter/requested 由调用方在锁内快照后传入,避免锁外读陈旧值 */
static void app_wifi_owner_log_transition(app_wifi_owner_t from, app_wifi_owner_t to,
                                          const char *caller, bool waiter, bool requested)
{
    if (from == to) {
        return;
    }
    ESP_LOGI(TAG, "op_owner: %s -> %s by %s waiter=%d requested=%d",
             app_wifi_owner_name(from), app_wifi_owner_name(to), caller,
             (int)waiter, (int)requested);
}

/* P2:拒绝日志限流——同一 caller+reason 2s 内只打一次(owner 与 schedule 共用) */
static bool app_wifi_log_should_emit(const char *key)
{
    int64_t now = app_wifi_now_ms();

    if (strcmp(key, s_owner_log_last_key) == 0 &&
        now - s_owner_log_last_ms < 2000) {
        return false;
    }
    app_copy_string(s_owner_log_last_key, sizeof(s_owner_log_last_key), key);
    s_owner_log_last_ms = now;
    return true;
}

static void app_wifi_owner_log_denied(const char *caller, const char *reason)
{
    char key[64];
    app_wifi_owner_t owner;
    bool waiter;
    bool requested;

    snprintf(key, sizeof(key), "owner|%s|%s", caller, reason);
    if (!app_wifi_log_should_emit(key)) {
        return;
    }
    app_wifi_tryconnect_state_lock();
    owner = s_wifi_owner.owner;
    waiter = s_wifi_owner.tryx_waiting;
    requested = s_wifi_owner.cleanup_requested;
    app_wifi_tryconnect_state_unlock();
    ESP_LOGW(TAG, "owner denied: caller=%s reason=%s owner=%s waiter=%d requested=%d",
             caller, reason, app_wifi_owner_name(owner), (int)waiter, (int)requested);
}

static void app_wifi_schedule_log_refused(const char *caller, const char *reason,
                                          const char *op_id, uint32_t gen)
{
    char key[64];

    snprintf(key, sizeof(key), "sched|%s|%s", caller, reason);
    if (!app_wifi_log_should_emit(key)) {
        return;
    }
    ESP_LOGW(TAG, "auto_connect: schedule refused caller=%s reason=%s op=%s gen=%u",
             caller, reason, (op_id && op_id[0]) ? op_id : "-", (unsigned)gen);
}

static app_wifi_owner_act_t app_wifi_owner_step_ev(app_wifi_owner_ev_t ev, const char *caller)
{
    app_wifi_owner_t from = APP_WIFI_OWNER_NONE;
    app_wifi_owner_t to;
    app_wifi_owner_act_t act;

    bool waiter_snap;
    bool requested_snap;

    app_wifi_tryconnect_state_lock();
    act = app_wifi_owner_step_locked(ev, &from);
    to = s_wifi_owner.owner;
    waiter_snap = s_wifi_owner.tryx_waiting;
    requested_snap = s_wifi_owner.cleanup_requested;
    /* handover 记账已收进 app_wifi_owner_step_locked() 统一处理（S6 修复） */
    app_wifi_tryconnect_state_unlock();
    app_wifi_owner_log_transition(from, to, caller, waiter_snap, requested_snap);
    /* B3:进入/离开 CLEANUP_FAILED 各一条带 op_id 的日志(离线现场唯一证据) */
    if (to == APP_WIFI_OWNER_CLEANUP_FAILED && from != to) {
        ESP_LOGE(TAG, "cleanup state: -> CLEANUP_FAILED op=%s by %s",
                 s_wifi_restart_op_id, caller);
    }
    /* BOOT_RESET 事件保留说明(评审条件):生产固件无调用点(grep 证实),
     * 保留用于主机测试注入(粘性清除语义覆盖)与未来显式恢复通道;
     * 任何运行期接线必须单独评审。原"cleared by boot"死日志分支已删。 */
    return act;
}

/* TRYX 阻塞取得:先置 waiter(与 CAS 同一临界区,R1),再轮询。
 * 返回 0=取得, -1=busy(超时), -2=CLEANUP_FAILED(立即拒绝)。 */
static int app_wifi_claim_tryx(uint32_t wait_ms)
{
    int64_t deadline;
    app_wifi_owner_act_t act;

    app_wifi_tryconnect_state_lock();
    if (s_wifi_owner.owner == APP_WIFI_OWNER_CLEANUP_FAILED) {
        app_wifi_tryconnect_state_unlock();
        app_wifi_owner_log_denied("tryconnect_begin", "cleanup_failed");
        return -2;
    }
    s_wifi_owner.tryx_waiting = true;
    app_wifi_tryconnect_state_unlock();

    deadline = app_wifi_now_ms() + (int64_t)wait_ms;
    for (;;) {
        act = app_wifi_owner_step_ev(APP_WIFI_OWNER_EV_CLAIM_TRYX, "tryconnect_begin");
        if (act == APP_WIFI_OWNER_ACT_ACCEPT) {
            return 0;
        }
        if (act == APP_WIFI_OWNER_ACT_DENY_FAILED) {
            (void)app_wifi_owner_step_ev(APP_WIFI_OWNER_EV_TRYX_GIVEUP, "tryconnect_begin");
            app_wifi_owner_log_denied("tryconnect_begin", "cleanup_failed");
            return -2;
        }
        if (app_wifi_now_ms() >= deadline) {
            (void)app_wifi_owner_step_ev(APP_WIFI_OWNER_EV_TRYX_GIVEUP, "tryconnect_begin");
            app_wifi_owner_log_denied("tryconnect_begin", "wait_timeout");
            return -1;
        }
        vTaskDelay(pdMS_TO_TICKS(50));
    }
}

/* AUTO 非阻塞取得(含事件旁路) */
static app_wifi_owner_act_t app_wifi_claim_auto(const char *caller)
{
    app_wifi_owner_act_t act = app_wifi_owner_step_ev(APP_WIFI_OWNER_EV_CLAIM_AUTO, caller);

    if (act != APP_WIFI_OWNER_ACT_ACCEPT) {
        const char *reason = (act == APP_WIFI_OWNER_ACT_DENY_WAITER) ? "tryx_waiting" :
                             (act == APP_WIFI_OWNER_ACT_DENY_FAILED) ? "cleanup_failed" :
                                                                       "owner_busy";
        app_wifi_owner_log_denied(caller, reason);
    }
    return act;
}

/* S6 修复：handover 已交接但有界唤醒失败时，进入可诊断的终态，
 * **不得**把 owner 直接放回 NONE（那会出现"清理没跑、owner 却显示空闲"的
 * 假恢复）。CLEANUP_FAILED 为粘性：拒绝后续 STA 操作，需 config.set+reboot
 * 或断电恢复——与 B3/C2 既有语义一致。 */
static void app_wifi_cleanup_wake_failed(const char *caller)
{
    char op_id[24];
    app_wifi_owner_t owner_snap;
    bool fired = false;

    app_wifi_tryconnect_state_lock();
    owner_snap = s_wifi_owner.owner;
    if (owner_snap == APP_WIFI_OWNER_CLEANUP) {
        (void)app_wifi_owner_step_locked(APP_WIFI_OWNER_EV_CLEANUP_FAIL, NULL);
        app_copy_string(op_id, sizeof(op_id), s_wifi_restart_op_id);
        fired = true;
    }
    app_wifi_tryconnect_state_unlock();
    if (fired) {
        ESP_LOGE(TAG, "cleanup wake failed -> CLEANUP_FAILED op=%s by %s",
                 op_id, caller);
    } else {
        /* 锁内快照，避免锁外读取并发变化 */
        ESP_LOGE(TAG, "cleanup wake failed (owner=%s) by %s",
                 app_wifi_owner_name(owner_snap), caller);
    }
}

/* 释放(TRYX/AUTO/APPLY 统一出口);若存在 cleanup 请求,直接移交并唤醒 restart。 */
static void app_wifi_owner_release(app_wifi_owner_ev_t ev, const char *caller)
{
    app_wifi_owner_act_t act = app_wifi_owner_step_ev(ev, caller);

    if (act == APP_WIFI_OWNER_ACT_HANDOVER && !app_wifi_restart_wake()) {
        /* S6 修复：不再只打日志留 CLEANUP；进入明确终态 */
        app_wifi_cleanup_wake_failed(caller);
    }
}

/* C2-fencing:原子"检查 abort + FAILED 转换"——同一临界区，关闭
 * "检查后、转换前"被其他主体改动的窗口。返回 true=已转换(含日志)。 */
static bool app_wifi_owner_cleanup_abort_consume(const char *caller)
{
    bool fired = false;
    char op_id[24];

    app_wifi_tryconnect_state_lock();
    if (s_wifi_cleanup_abort && s_wifi_owner.owner == APP_WIFI_OWNER_CLEANUP) {
        (void)app_wifi_owner_step_locked(APP_WIFI_OWNER_EV_CLEANUP_FAIL, NULL);
        app_copy_string(op_id, sizeof(op_id), s_wifi_restart_op_id);
        /* started_ms / restart_kind 已由 step_locked 的统一出口清理（单一来源） */
        fired = true;
    }
    app_wifi_tryconnect_state_unlock();
    if (fired) {
        ESP_LOGE(TAG, "cleanup aborted by watchdog op=%s by %s", op_id, caller);
    }
    return fired;
}

/* cleanup 请求(cmd.c cleanup 调用):成功返回 true;CLEANUP_FAILED 或唤醒失败返回 false。 */
static bool app_wifi_owner_cleanup_request(const char *op_id)
{
    app_wifi_owner_act_t act;

    app_wifi_tryconnect_state_lock();
    app_copy_string(s_wifi_restart_op_id, sizeof(s_wifi_restart_op_id), op_id ? op_id : "");
    app_wifi_tryconnect_state_unlock();

    act = app_wifi_owner_step_ev(APP_WIFI_OWNER_EV_CLEANUP_REQUEST, "cleanup_request");
    if (act == APP_WIFI_OWNER_ACT_DENY_FAILED) {
        ESP_LOGE(TAG, "cleanup request rejected: CLEANUP_FAILED sticky op=%s",
                 op_id ? op_id : "?");
        return false;
    }
    if (act == APP_WIFI_OWNER_ACT_NOTIFY && !app_wifi_restart_wake()) {
        /* S6 修复（P1）：与 HANDOVER 同口径——清理未执行就不得释放 owner。
         * 旧行为是 CLEANUP_DONE→NONE，等于"没清理却显示空闲"的假恢复。 */
        app_wifi_cleanup_wake_failed("cleanup_request");
        return false;
    }
    return true;
}

/* 公共入口(cmd.c 使用)。 */
bool app_wifi_cleanup_request(const char *op_id)
{
    return app_wifi_owner_cleanup_request(op_id);
}

/* B5(第三轮):活动 operation 登记——scheduled/task run 日志的 op 字段来源。 */
void app_wifi_set_active_operation(const char *op_id)
{
    app_wifi_tryconnect_state_lock();
    app_copy_string(s_wifi_active_op_id, sizeof(s_wifi_active_op_id), op_id ? op_id : "");
    app_wifi_tryconnect_state_unlock();
}

/* 按 id 匹配清除——旧 operation 终态不得误清新 operation 的 ID(评审条件)。 */
void app_wifi_clear_active_operation(const char *op_id)
{
    app_wifi_tryconnect_state_lock();
    if (op_id != NULL && s_wifi_active_op_id[0] != '\0' &&
        strcmp(s_wifi_active_op_id, op_id) == 0) {
        s_wifi_active_op_id[0] = '\0';
    }
    app_wifi_tryconnect_state_unlock();
}

/* monitor 1s 节拍:cleanup 看门狗 + 事件旁路 pending 接续(C2/C3)。 */
void app_wifi_owner_monitor_tick(void)
{
    int64_t now = app_wifi_now_ms();
    app_wifi_owner_t owner;
    int64_t started;
    char op_id[24];

    app_wifi_tryconnect_state_lock();
    owner = s_wifi_owner.owner;
    started = s_wifi_cleanup_started_ms;
    app_copy_string(op_id, sizeof(op_id), s_wifi_restart_op_id);
    app_wifi_tryconnect_state_unlock();

    if (owner == APP_WIFI_OWNER_CLEANUP && started > 0) {
        int64_t elapsed = now - started;

        if (elapsed > 25000) {
            /* C2-fencing:只请求中止，不夺权——owner 保持 CLEANUP，
             * CLEANUP_FAILED 由 restart 任务在安全点(apply_cfg 返回后的边界)自转换 */
            bool abort_requested = false;

            app_wifi_tryconnect_state_lock();
            if (s_wifi_owner.owner == APP_WIFI_OWNER_CLEANUP && !s_wifi_cleanup_abort) {
                s_wifi_cleanup_abort = true;
                abort_requested = true;
            }
            app_wifi_tryconnect_state_unlock();
            if (abort_requested) {
                ESP_LOGE(TAG, "cleanup watchdog: abort requested (owner stays CLEANUP) "
                              "op=%s elapsed=%lldms", op_id, (long long)elapsed);
            }
        } else if (elapsed > 12000 &&
                   (s_wifi_cleanup_last_nudge_ms == 0 ||
                    now - s_wifi_cleanup_last_nudge_ms >= 12000)) {
            s_wifi_cleanup_last_nudge_ms = now;
            ESP_LOGW(TAG, "cleanup watchdog: re-notify op=%s elapsed=%lldms",
                     op_id, (long long)elapsed);
            (void)app_wifi_restart_wake();
        }
    } else {
        s_wifi_cleanup_last_nudge_ms = 0;
    }

    if (s_wifi_pmf_required_pending && owner == APP_WIFI_OWNER_NONE) {
        (void)app_wifi_schedule_connect_task(0, "pmf_pending");
    }
}

static bool app_wifi_tryconnect_is_active(void)
{
    bool active;

    app_wifi_tryconnect_state_lock();
    active = s_tryconnect_active && s_tryconnect_phase != APP_WIFI_TRY_PHASE_IDLE;
    app_wifi_tryconnect_state_unlock();
    return active;
}

static app_wifi_try_phase_t app_wifi_tryconnect_get_phase(void)
{
    app_wifi_try_phase_t phase;

    app_wifi_tryconnect_state_lock();
    phase = s_tryconnect_phase;
    app_wifi_tryconnect_state_unlock();
    return phase;
}

static app_wifi_try_result_t app_wifi_tryconnect_get_result(void)
{
    app_wifi_try_result_t result;

    app_wifi_tryconnect_state_lock();
    result = s_tryconnect_result;
    app_wifi_tryconnect_state_unlock();
    return result;
}

static bool app_wifi_tryconnect_cancel_get(void)
{
    bool cancel;

    app_wifi_tryconnect_state_lock();
    cancel = s_tryconnect_cancel_requested;
    app_wifi_tryconnect_state_unlock();
    return cancel;
}

static bool app_wifi_tryconnect_begin(const char *ssid, bool require_ip, bool wifi_only)
{
    bool ok = false;

    app_wifi_tryconnect_state_lock();
    if (!s_tryconnect_active && s_tryconnect_phase == APP_WIFI_TRY_PHASE_IDLE &&
        (s_wifi_owner.owner == APP_WIFI_OWNER_NONE ||
         s_wifi_owner.owner == APP_WIFI_OWNER_TRYX)) {
        s_wifi_owner.owner = APP_WIFI_OWNER_TRYX;   /* 已由 claim_tryx 取得 */
        s_wifi_owner.tryx_waiting = false;
        s_tryconnect_active = true;
        s_tryconnect_phase = APP_WIFI_TRY_PHASE_PRE_SCAN;
        s_tryconnect_cancel_requested = false;
        s_tryconnect_require_ip = require_ip;
        s_tryconnect_wifi_only = wifi_only;
        s_tryconnect_associated = false;
        s_trial_verify_gen = 0;
        s_tryconnect_result = APP_WIFI_TRY_TIMEOUT;
        app_copy_string(s_tryconnect_candidate_ssid, sizeof(s_tryconnect_candidate_ssid), ssid);
        s_tryconnect_candidate_ssid_len =
            (uint8_t)strlen(s_tryconnect_candidate_ssid);
        memset(s_tryconnect_candidate_bssid, 0, sizeof(s_tryconnect_candidate_bssid));
        s_tryconnect_candidate_bssid_valid = false;
        ok = true;
    }
    app_wifi_tryconnect_state_unlock();
    return ok;
}

static void app_wifi_tryconnect_release(void)
{
    app_wifi_owner_act_t act;
    app_wifi_owner_t from = APP_WIFI_OWNER_NONE;
    bool waiter_snap;
    bool requested_snap;

    app_wifi_tryconnect_state_lock();
    act = app_wifi_owner_step_locked(APP_WIFI_OWNER_EV_RELEASE_TRYX, &from);
    waiter_snap = s_wifi_owner.tryx_waiting;
    requested_snap = s_wifi_owner.cleanup_requested;
    s_tryconnect_active = false;
    s_tryconnect_phase = APP_WIFI_TRY_PHASE_IDLE;
    s_tryconnect_cancel_requested = false;
    s_tryconnect_require_ip = false;
    s_tryconnect_candidate_ssid[0] = '\0';
    s_tryconnect_candidate_ssid_len = 0;
    memset(s_tryconnect_candidate_bssid, 0, sizeof(s_tryconnect_candidate_bssid));
    s_tryconnect_candidate_bssid_valid = false;
#ifdef APP_C1_TEST_HOOKS
    s_wifi_test_ignore_candidate_disc = false;
#endif
    app_wifi_tryconnect_state_unlock();
    app_wifi_owner_log_transition(from, s_wifi_owner.owner, "tryconnect_release",
                                  waiter_snap, requested_snap);
    if (act == APP_WIFI_OWNER_ACT_HANDOVER && !app_wifi_restart_wake()) {
        /* S6 修复：此路径原先只打日志（且因绕过 step_ev 连记账都缺失）→ 粘滞 */
        app_wifi_cleanup_wake_failed("tryconnect_release");
    }
}

static void app_wifi_tryconnect_set_phase(app_wifi_try_phase_t phase)
{
    app_wifi_tryconnect_state_lock();
    s_tryconnect_phase = phase;
    app_wifi_tryconnect_state_unlock();
}

static void app_wifi_tryconnect_set_result_done(app_wifi_try_result_t result)
{
    app_wifi_tryconnect_state_lock();
    if (s_tryconnect_phase != APP_WIFI_TRY_PHASE_IDLE &&
        s_tryconnect_phase != APP_WIFI_TRY_PHASE_DONE) {
        s_tryconnect_result = result;
        s_tryconnect_phase = APP_WIFI_TRY_PHASE_DONE;
    }
    app_wifi_tryconnect_state_unlock();
}

#define APP_WIFI_PROFILE_ATTEMPTED_MASK_BITS ((unsigned)(sizeof(s_wifi_attempted_mask) * 8U))

extern app_config_t s_config;

static esp_netif_t *s_sta_netif;
wifi_runtime_t s_wifi = {0};
static TaskHandle_t s_wifi_connect_task = NULL;
static TaskHandle_t s_wifi_boot_monitor_task = NULL;
static app_wifi_profile_t s_wifi_profiles[APP_WIFI_PROFILE_MAX];
static size_t s_wifi_profile_count = 0;
static bool s_wifi_profiles_dirty = true;
static uint32_t s_profiles_revision;
static bool s_profiles_empty;
static int s_wifi_active_profile_index = -1;
static uint8_t s_wifi_attempted_mask = 0;
static int64_t s_wifi_startup_retry_at_ms = 0;
static int64_t s_sta_connected_at_ms = 0;
static bool s_wifi_sta_connecting = false;
/* DEF-NET-001 选 B 条件 2:tryconnect 验证等待上限(具名常量,25s =
 * netcheck 总预算同值;到期拆链,worker 按 verify_timeout 收尾) */
#define APP_NETCHECK_VERIFY_WAIT_MS 25000
static bool s_wifi_fast_path_pending = false;
/* WIFI-OP-RESOURCE-RACE:auto-connect 任务最近一次调度者(B5,调度时刻打印) */
static const char *s_wifi_connect_task_caller = "unknown";
/* B5(第三轮):任务参数——携带调度时捕获的 caller/op/gen,task run 行使用,
 * 不重新读取(执行时可能已变化)。单实例任务栅栏保证不被并发覆写。 */
typedef struct {
    TickType_t delay_ticks;
    const char *caller;
    char op_id[24];
    uint32_t gen;
    int64_t scheduled_ms;
} app_wifi_auto_task_arg_t;
static app_wifi_auto_task_arg_t s_wifi_auto_task_arg;
/* 与 fast_path_pending 配套:为 true 时 connect task 只走正式 SSID,
 * 失败也不进入 profile 扫描(BLE 连接期间的降级路径)。 */
static bool s_wifi_formal_only_pending = false;
static SemaphoreHandle_t s_wifi_restart_lock = NULL;
static StaticSemaphore_t s_wifi_restart_lock_buf;
static portMUX_TYPE s_wifi_restart_lock_mux = portMUX_INITIALIZER_UNLOCKED;
/* BLE 救援命令独占 Wi-Fi:暂停新的自动重连调度,等待当前 connect task 退出,
 * 并串行化扫描,避免 STA 失败重连时 network.scan 返回空列表。 */
static volatile bool s_wifi_auto_connect_suspended = false;
static SemaphoreHandle_t s_wifi_scan_lock = NULL;
static StaticSemaphore_t s_wifi_scan_lock_buf;
static portMUX_TYPE s_wifi_scan_lock_mux = portMUX_INITIALIZER_UNLOCKED;
_Static_assert(sizeof(s_wifi.scan_records_storage) >=
                   sizeof(wifi_ap_record_t) * WIFI_SCAN_LIST_SIZE,
               "scan_records_storage must fit WIFI_SCAN_LIST_SIZE records");

_Static_assert(sizeof(TaskHandle_t) == sizeof(((wifi_runtime_t *)0)->restart_task),
               "TaskHandle_t must be same size as restart_task pointer");

static void app_wifi_restart_lock(void)
{
    SemaphoreHandle_t lock = app_mutex_ensure(&s_wifi_restart_lock, &s_wifi_restart_lock_buf,
                                              &s_wifi_restart_lock_mux, true);
    xSemaphoreTakeRecursive(lock, portMAX_DELAY);
}

static void app_wifi_restart_unlock(void)
{
    if (s_wifi_restart_lock != NULL) {
        xSemaphoreGiveRecursive(s_wifi_restart_lock);
    }
}

static bool app_wifi_scan_lock(void)
{
    SemaphoreHandle_t lock = app_mutex_ensure(&s_wifi_scan_lock, &s_wifi_scan_lock_buf,
                                              &s_wifi_scan_lock_mux, true);
    /* R-SCAN-3:20s 有界获取,取不到返 false(调用方回 busy 语义)——分发任务
     * 不许 portMAX_DELAY 等射频相关锁 */
    return xSemaphoreTakeRecursive(lock, pdMS_TO_TICKS(20000)) == pdTRUE;
}

static void app_wifi_scan_unlock(void)
{
    if (s_wifi_scan_lock != NULL) {
        xSemaphoreGiveRecursive(s_wifi_scan_lock);
    }
}

#define S_WIFI_SCAN_RECORDS \
    ((wifi_ap_record_t *)s_wifi.scan_records_storage)

void app_wifi_mark_profiles_dirty(void)
{
    app_wifi_profiles_lock();
    s_wifi_profiles_dirty = true;
    ++s_profiles_revision;
    s_profiles_empty = false;
    app_wifi_profiles_unlock();
}

bool app_wifi_scan_record_at(uint16_t index,
                             const char **ssid_out,
                             int8_t *rssi_out,
                             uint8_t *authmode_out)
{
    wifi_ap_record_t *records = S_WIFI_SCAN_RECORDS;
    bool ok = false;
    app_wifi_runtime_lock();
    if (index < s_wifi.scan_count) {
        if (ssid_out != NULL) {
            *ssid_out = (const char *)records[index].ssid;
        }
        if (rssi_out != NULL) {
            *rssi_out = records[index].rssi;
        }
        if (authmode_out != NULL) {
            *authmode_out = (uint8_t)records[index].authmode;
        }
        ok = true;
    }
    app_wifi_runtime_unlock();
    return ok;
}

bool app_wifi_scan_record_bssid(uint16_t index, char *out, size_t out_size)
{
    wifi_ap_record_t *records = S_WIFI_SCAN_RECORDS;
    bool ok = false;

    if (out == NULL || out_size < 18) {
        return false;
    }
    out[0] = '\0';
    app_wifi_runtime_lock();
    if (index < s_wifi.scan_count) {
        const uint8_t *b = records[index].bssid;
        snprintf(out, out_size, "%02x:%02x:%02x:%02x:%02x:%02x",
                 b[0], b[1], b[2], b[3], b[4], b[5]);
        ok = true;
    }
    app_wifi_runtime_unlock();
    return ok;
}

void app_wifi_sta_config_updated(void)
{
    app_wifi_mark_profiles_dirty();
    app_wifi_profiles_lock();
    s_wifi_attempted_mask = 0;
    s_wifi_active_profile_index = -1;
    app_wifi_profiles_unlock();
}

/* AP/APSTA strings exist only to read legacy NVS values; runtime forces STA and
 * cfg_validate_net_mode() rejects any non-STA write. */
const char *app_network_mode_to_string(uint8_t mode)
{
    switch (mode) {
    case NET_MODE_STA:
        return "sta";
    case NET_MODE_APSTA:
        return "apsta";
    case NET_MODE_AP:
    default:
        return "ap";
    }
}

uint8_t app_network_mode_from_string(const char *mode)
{
    if (strcmp(mode, "sta") == 0) {
        return NET_MODE_STA;
    }
    if (strcmp(mode, "apsta") == 0) {
        return NET_MODE_APSTA;
    }
    return NET_MODE_AP;
}

static void app_set_sta_ip_strings(const esp_netif_ip_info_t *ip_info)
{
    app_wifi_runtime_lock();
    if (ip_info == NULL) {
        app_copy_string(s_wifi.sta_ip, sizeof(s_wifi.sta_ip), "0.0.0.0");
        app_copy_string(s_wifi.sta_gateway, sizeof(s_wifi.sta_gateway), "0.0.0.0");
        app_copy_string(s_wifi.sta_netmask, sizeof(s_wifi.sta_netmask), "0.0.0.0");
        app_wifi_runtime_unlock();
        return;
    }

    snprintf(s_wifi.sta_ip, sizeof(s_wifi.sta_ip), IPSTR, IP2STR(&ip_info->ip));
    snprintf(s_wifi.sta_gateway, sizeof(s_wifi.sta_gateway), IPSTR, IP2STR(&ip_info->gw));
    snprintf(s_wifi.sta_netmask, sizeof(s_wifi.sta_netmask), IPSTR, IP2STR(&ip_info->netmask));
    app_wifi_runtime_unlock();
}

/* ---------------------------------------------------------------------------
 * 静态 IP 冲突检测(RFC 5227 简化版):拿到静态 IP 且 STA 连上后,对自身 IP
 * 发 ARP 请求;若局域网里有其它设备应答(ARP 表里出现非自身 MAC 的条目),
 * 即判定冲突,置 s_wifi.sta_ip_conflict —— 状态接口透出,前端弹窗提示改址。
 * ------------------------------------------------------------------------- */
static TaskHandle_t s_ip_conflict_task = NULL;
static bool s_ip_conflict_starting = false;
static bool s_ip_conflict_recheck = false;
static uint32_t s_ip_conflict_recheck_gen = 0;

static void app_sta_ip_conflict_check_start(uint32_t gen);

static void app_sta_ip_conflict_check_task(void *arg)
{
    (void)arg;
    esp_netif_ip_info_t ip_info;
    ip4_addr_t probe_ip;
    struct eth_addr *entry_mac = NULL;
    const ip4_addr_t *entry_ip = NULL;
    uint8_t own_mac[6] = {0};
    char ip_str[16];
    app_ip_conflict_evidence_t evidence = APP_IP_CONFLICT_EV_NONE;
    /* 代次由 GOT_IP 请求启动时捕获并传入,不在 worker 内重读。 */
    uint32_t gen = (uint32_t)(uintptr_t)arg;
    int i;

    vTaskDelay(pdMS_TO_TICKS(400));
    if (s_sta_netif == NULL ||
        esp_netif_get_ip_info(s_sta_netif, &ip_info) != ESP_OK) {
        ESP_LOGW(TAG, "static ip conflict check: netif/ip info unavailable");
        goto done;
    }
    {
        struct netif *netif_lwip = (struct netif *)esp_netif_get_netif_impl(s_sta_netif);

        if (netif_lwip == NULL) {
            ESP_LOGW(TAG, "static ip conflict check: lwip netif unavailable");
            goto done;
        }
        probe_ip.addr = ip_info.ip.addr;
        for (i = 0; i < 3; i++) {
            etharp_request(netif_lwip, &probe_ip);
            vTaskDelay(pdMS_TO_TICKS(400));
        }
        vTaskDelay(pdMS_TO_TICKS(1000));
        snprintf(ip_str, sizeof(ip_str), IPSTR, IP2STR(&ip_info.ip));
        if (etharp_find_addr(netif_lwip, &probe_ip, &entry_mac, &entry_ip) >= 0 &&
            entry_mac != NULL) {
            if (esp_wifi_get_mac(WIFI_IF_STA, own_mac) != ESP_OK) {
                /* 读取自身 MAC 失败 = 无法判定,不得误报 CONFLICT。 */
                evidence = APP_IP_CONFLICT_EV_MAC_UNAVAILABLE;
                ESP_LOGW(TAG, "static ip %s: own MAC unavailable, conflict unknown", ip_str);
            } else if (memcmp(entry_mac->addr, own_mac, sizeof(own_mac)) == 0) {
                evidence = APP_IP_CONFLICT_EV_OWN_MAC;
                ESP_LOGI(TAG, "static ip %s: ARP entry is own MAC, no conflict", ip_str);
            } else {
                evidence = APP_IP_CONFLICT_EV_FOREIGN_MAC;
                ESP_LOGW(TAG, "static ip CONFLICT: %s answered by %02x:%02x:%02x:%02x:%02x:%02x",
                         ip_str, entry_mac->addr[0], entry_mac->addr[1], entry_mac->addr[2],
                         entry_mac->addr[3], entry_mac->addr[4], entry_mac->addr[5]);
            }
        } else {
            evidence = APP_IP_CONFLICT_EV_NO_ARP_ENTRY;
            ESP_LOGI(TAG, "static ip %s: no ARP answer, no conflict", ip_str);
        }
    }

done:
    {
        app_ip_conflict_state_t state = app_ip_conflict_decide(evidence);
        bool publish = false;
        bool recheck;
        uint32_t recheck_gen;
        bool use_static = false;

        /* 发布前复核模式:DHCP 下不得产出 CLEAR/CONFLICT。 */
        app_config_lock();
        use_static = (s_config.sta_use_static != 0);
        app_config_unlock();

        app_wifi_runtime_lock();
        /* 旧链路的结果不得覆盖复位后的 UNKNOWN:模式、代次、链路均有效才发布。 */
        if (use_static && gen == s_wifi.link_gen &&
            s_wifi.sta_connected && s_wifi.sta_has_ip) {
            s_wifi.sta_ip_conflict = state;
            publish = true;
        }
        s_ip_conflict_task = NULL;
        recheck = s_ip_conflict_recheck;
        recheck_gen = s_ip_conflict_recheck_gen;
        s_ip_conflict_recheck = false;
        s_ip_conflict_recheck_gen = 0;
        app_wifi_runtime_unlock();
        if (publish) {
            ESP_LOGI(TAG, "static ip conflict state=%s", app_ip_conflict_state_name(state));
        } else {
            ESP_LOGW(TAG, "static ip conflict result dropped (mode/link changed, gen=%u)",
                     (unsigned)gen);
        }
        if (recheck) {
            bool restart = false;
            bool static_now = false;

            /* 补探测前复核:模式仍为静态、代次仍有效、链路仍在线。 */
            app_config_lock();
            static_now = (s_config.sta_use_static != 0);
            app_config_unlock();
            if (static_now) {
                app_wifi_runtime_lock();
                restart = (recheck_gen == s_wifi.link_gen &&
                           s_wifi.sta_connected && s_wifi.sta_has_ip);
                app_wifi_runtime_unlock();
            }
            if (restart) {
                /* 旧 worker 运行期间有新链路 GOT_IP:补一次探测,不静默丢弃。 */
                app_sta_ip_conflict_check_start(recheck_gen);
            } else {
                ESP_LOGI(TAG, "static ip conflict recheck dropped (mode/link changed)");
            }
        }
    }
    vTaskDelete(NULL);
}

static void app_sta_ip_conflict_check_start(uint32_t gen)
{
    TaskHandle_t h = NULL;

    app_wifi_runtime_lock();
    if (s_ip_conflict_task != NULL || s_ip_conflict_starting) {
        s_ip_conflict_recheck = true;
        s_ip_conflict_recheck_gen = gen;
        app_wifi_runtime_unlock();
        ESP_LOGI(TAG, "static ip conflict check running: recheck queued");
        return;
    }
    s_ip_conflict_starting = true;
    /* 检查进行中:对外保持 UNKNOWN,避免把"尚未完成"读成 CLEAR。 */
    s_wifi.sta_ip_conflict = APP_IP_CONFLICT_UNKNOWN;
    app_wifi_runtime_unlock();

    if (xTaskCreate(app_sta_ip_conflict_check_task, "ip_conflict", 2560,
                    (void *)(uintptr_t)gen, 3, &h) != pdPASS) {
        app_wifi_runtime_lock();
        s_ip_conflict_starting = false;
        s_wifi.sta_ip_conflict = APP_IP_CONFLICT_UNKNOWN;
        app_wifi_runtime_unlock();
        ESP_LOGW(TAG, "static ip conflict check task create failed: state=unknown");
        return;
    }
    app_wifi_runtime_lock();
    s_ip_conflict_task = h;
    s_ip_conflict_starting = false;
    app_wifi_runtime_unlock();
}

bool app_network_mode_has_sta(uint8_t mode)
{
    (void)mode;
    return true;
}

static int64_t app_wifi_now_ms(void)
{
    return esp_timer_get_time() / 1000;
}

static void app_wifi_set_startup_fallback_reason(const char *reason)
{
    app_wifi_runtime_lock();
    app_copy_string(s_wifi.startup_fallback_reason,
                    sizeof(s_wifi.startup_fallback_reason),
                    reason != NULL ? reason : "none");
    app_wifi_runtime_unlock();
}

static void app_wifi_stop_startup_connect_window(void)
{
    app_wifi_runtime_lock();
    s_wifi.startup_connect_active = false;
    s_wifi.startup_connect_deadline_ms = 0;
    s_wifi_fast_path_pending = false;
    s_wifi_formal_only_pending = false;
    app_wifi_runtime_unlock();
    s_wifi_startup_retry_at_ms = 0;
    s_wifi_sta_connecting = false;
    s_wifi_rt_armed = true;   /* 启动阶段结束,运行时兜底自此常驻 */
    s_wifi_ble_fast_retry_at_ms = 0;
    s_wifi_ble_fast_cycle = 0;
}

static void app_wifi_start_startup_connect_window(void)
{
    uint8_t net_mode;
    app_config_lock();
    net_mode = s_config.net_mode;
    app_config_unlock();
    if (net_mode != NET_MODE_STA) {
        app_wifi_stop_startup_connect_window();
        return;
    }

    app_wifi_runtime_lock();
    s_wifi.startup_connect_active = true;
    s_wifi.startup_connect_deadline_ms = app_wifi_now_ms() + APP_WIFI_STA_STARTUP_TIMEOUT_MS;
    s_wifi_fast_path_pending = true;
    s_wifi_formal_only_pending = false;
    app_wifi_runtime_unlock();
    s_wifi_startup_retry_at_ms = app_wifi_now_ms() + APP_WIFI_STA_STARTUP_RETRY_INTERVAL_MS;
    /* 新的连通性纪元(启动/apply 重启):运行时兜底退避归零 */
    s_wifi_rt_retry_at_ms = 0;
    s_wifi_rt_retry_step = 0;
    s_wifi_rt_retry_cycle = 0;
    s_wifi_ble_fast_retry_at_ms = 0;
    s_wifi_ble_fast_cycle = 0;
    app_wifi_set_startup_fallback_reason("none");
}

static bool app_parse_ipv4_str(const char *s, esp_ip4_addr_t *out)
{
    ip4_addr_t parsed;

    if (s == NULL || out == NULL) {
        return false;
    }
    if (!ip4addr_aton(s, &parsed) || ip4_addr_isany_val(parsed)) {
        return false;
    }
    out->addr = parsed.addr;
    return true;
}

/* M2-02:静态 DNS 解析回调(host-order)与计划应用。
 * 空槽位写入 0.0.0.0(lwip 按未配置处理),避免静态 DNS 残留;设置失败返回
 * 具体阶段,交给既有 apply 失败/恢复链。 */
static bool app_dns_parse_host(const char *text, uint32_t *out)
{
    ip4_addr_t parsed;

    if (text == NULL || out == NULL) {
        return false;
    }
    if (!ip4addr_aton(text, &parsed) || ip4_addr_isany_val(parsed)) {
        return false;
    }
    *out = lwip_ntohl(parsed.addr);
    return true;
}

static esp_err_t app_apply_sta_dns_plan(const sta_dns_plan_t *plan,
                                        app_wifi_apply_stage_t fail_stage,
                                        app_wifi_apply_stage_t *stage_out)
{
    esp_netif_dns_info_t dns = {0};
    esp_err_t err;

    if (plan == NULL || s_sta_netif == NULL) {
        if (stage_out != NULL) {
            *stage_out = fail_stage;
        }
        return ESP_ERR_INVALID_STATE;
    }
    dns.ip.type = ESP_IPADDR_TYPE_V4;
    /* 空槽 = SKIP:IDF 拒绝 set_dns(ANY),不能写 0.0.0.0 清除。 */
    if (plan->main_dns.action == STA_DNS_ACTION_SET) {
        dns.ip.u_addr.ip4.addr = lwip_htonl(plan->main_dns.addr);
        err = esp_netif_set_dns_info(s_sta_netif, ESP_NETIF_DNS_MAIN, &dns);
        if (err != ESP_OK) {
            ESP_LOGE(TAG, "set dns MAIN failed: %s", esp_err_to_name(err));
            if (stage_out != NULL) {
                *stage_out = fail_stage;
            }
            return err;
        }
    }
    if (plan->backup_dns.action == STA_DNS_ACTION_SET) {
        dns.ip.u_addr.ip4.addr = lwip_htonl(plan->backup_dns.addr);
        err = esp_netif_set_dns_info(s_sta_netif, ESP_NETIF_DNS_BACKUP, &dns);
        if (err != ESP_OK) {
            ESP_LOGE(TAG, "set dns BACKUP failed: %s", esp_err_to_name(err));
            if (stage_out != NULL) {
                *stage_out = fail_stage;
            }
            return err;
        }
    }
    return ESP_OK;
}

static esp_err_t app_configure_sta_static_ip(const app_wifi_apply_cfg_t *cfg,
                                             app_wifi_apply_stage_t *stage_out)
{
    esp_netif_ip_info_t ip_info = {0};
    char ip_str[sizeof(cfg->static_ip)];
    char gw_str[sizeof(cfg->static_gw)];
    char mask_str[sizeof(cfg->static_mask)];
    char dns1_str[sizeof(cfg->static_dns1)];
    char dns2_str[sizeof(cfg->static_dns2)];
    esp_err_t err;

    /* 必须使用调用方传入的配置快照(而非全局 s_config):LKG 恢复会用
     * 旧快照调用 app_wifi_apply_cfg(),若这里重读全局,失败恢复会再次
     * 应用新配置的静态 IP/DNS,而不是恢复 LKG。 */
    if (cfg == NULL) {
        if (stage_out != NULL) {
            *stage_out = APP_WIFI_APPLY_STAGE_STATIC_PARSE;
        }
        return ESP_ERR_INVALID_ARG;
    }
    if (s_sta_netif == NULL) {
        if (stage_out != NULL) {
            *stage_out = APP_WIFI_APPLY_STAGE_STATIC_PARSE;
        }
        return ESP_ERR_INVALID_STATE;
    }

    app_copy_string(ip_str, sizeof(ip_str), cfg->static_ip);
    app_copy_string(gw_str, sizeof(gw_str), cfg->static_gw);
    app_copy_string(mask_str, sizeof(mask_str), cfg->static_mask);
    app_copy_string(dns1_str, sizeof(dns1_str), cfg->static_dns1);
    app_copy_string(dns2_str, sizeof(dns2_str), cfg->static_dns2);

#ifdef APP_WIFI_FAULT_INJECT
    if (app_wifi_test_take_failure(APP_WIFI_APPLY_STAGE_STATIC_PARSE)) {
        if (stage_out != NULL) {
            *stage_out = APP_WIFI_APPLY_STAGE_STATIC_PARSE;
        }
        return ESP_ERR_INVALID_ARG;
    }
#endif
    if (!app_parse_ipv4_str(ip_str, &ip_info.ip) ||
        !app_parse_ipv4_str(gw_str, &ip_info.gw) ||
        !app_parse_ipv4_str(mask_str, &ip_info.netmask)) {
        ESP_LOGE(TAG, "static ip parse failed");
        if (stage_out != NULL) {
            *stage_out = APP_WIFI_APPLY_STAGE_STATIC_PARSE;
        }
        return ESP_ERR_INVALID_ARG;
    }

    /* M1-04(2026-11-02 裁决):dhcpc_stop 失败立即中止静态应用,不得带病
     * 继续 set_ip_info —— DHCP 客户端未停止时写静态地址会让 netif 处于
     * 不一致状态。失败进入恢复决策链,由恢复链决定救援路径。 */
#ifdef APP_WIFI_FAULT_INJECT
    if (app_wifi_test_take_failure(APP_WIFI_APPLY_STAGE_STATIC_DHCPC_STOP)) {
        if (stage_out != NULL) *stage_out = APP_WIFI_APPLY_STAGE_STATIC_DHCPC_STOP;
        return ESP_FAIL;
    }
#endif
    err = esp_netif_dhcpc_stop(s_sta_netif);
    if (err != ESP_OK && err != ESP_ERR_ESP_NETIF_DHCP_ALREADY_STOPPED) {
        ESP_LOGE(TAG, "static ip: dhcpc_stop failed: %s", esp_err_to_name(err));
        if (stage_out != NULL) {
            *stage_out = APP_WIFI_APPLY_STAGE_STATIC_DHCPC_STOP;
        }
        return err;
    }

#ifdef APP_WIFI_FAULT_INJECT
    if (app_wifi_test_take_failure(APP_WIFI_APPLY_STAGE_STATIC_SET_IP)) {
        if (stage_out != NULL) *stage_out = APP_WIFI_APPLY_STAGE_STATIC_SET_IP;
        return ESP_FAIL;
    }
#endif
    err = esp_netif_set_ip_info(s_sta_netif, &ip_info);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "static ip: set_ip_info failed: %s", esp_err_to_name(err));
        if (stage_out != NULL) {
            *stage_out = APP_WIFI_APPLY_STAGE_STATIC_SET_IP;
        }
        return err;
    }

    {
        sta_dns_plan_t dns_plan;

        if (!sta_dns_plan_build(dns1_str, dns2_str, app_dns_parse_host, &dns_plan)) {
            ESP_LOGE(TAG, "static ip: dns plan invalid");
            if (stage_out != NULL) {
                *stage_out = APP_WIFI_APPLY_STAGE_STATIC_PARSE;
            }
            return ESP_ERR_INVALID_ARG;
        }
#ifdef APP_WIFI_FAULT_INJECT
        if (app_wifi_test_take_failure(APP_WIFI_APPLY_STAGE_STATIC_SET_DNS)) {
            if (stage_out != NULL) *stage_out = APP_WIFI_APPLY_STAGE_STATIC_SET_DNS;
            return ESP_FAIL;
        }
#endif
        /* 空槽位也写入 0.0.0.0:静态 DNS 的"设置/清除"行为一致,不残留旧值。 */
        err = app_apply_sta_dns_plan(&dns_plan, APP_WIFI_APPLY_STAGE_STATIC_SET_DNS,
                                     stage_out);
        if (err != ESP_OK) {
            return err;
        }
    }

    ESP_LOGI(TAG, "static ip configured: ip=%s gw=%s mask=%s dns1=%s dns2=%s",
             ip_str, gw_str, mask_str,
             dns1_str[0] != '\0' ? dns1_str : "(none)",
             dns2_str[0] != '\0' ? dns2_str : "(none)");
    return ESP_OK;
}

static void app_wifi_load_saved_profiles(void)
{
    app_wifi_profile_t stored_profiles[APP_WIFI_PROFILE_MAX] = {0};
    size_t stored_count = 0;
    size_t read_index;
    size_t write_index = 0;
    char cfg_sta_ssid[sizeof(s_config.sta_ssid)];
    char cfg_sta_password[sizeof(s_config.sta_password)];
    bool cfg_sta_has_ssid;

    app_config_lock();
    cfg_sta_has_ssid = (s_config.sta_ssid[0] != '\0');
    if (cfg_sta_has_ssid) {
        app_copy_string(cfg_sta_ssid, sizeof(cfg_sta_ssid), s_config.sta_ssid);
        app_copy_string(cfg_sta_password, sizeof(cfg_sta_password), s_config.sta_password);
    } else {
        cfg_sta_ssid[0] = '\0';
        cfg_sta_password[0] = '\0';
    }
    app_config_unlock();

    app_wifi_profiles_lock();
    if (!s_wifi_profiles_dirty) {
        app_wifi_profiles_unlock();
        return;
    }

    uint32_t revision = s_profiles_revision;
    app_wifi_profiles_unlock();
    bool loaded = app_config_load_wifi_profiles(stored_profiles, APP_WIFI_PROFILE_MAX,
                                                &stored_count) == ESP_OK;
    if (!loaded) {
        stored_count = 0;
    }
    if (stored_count > APP_WIFI_PROFILE_MAX) {
        stored_count = APP_WIFI_PROFILE_MAX;
    }

    app_wifi_profiles_lock();
    memset(s_wifi_profiles, 0, sizeof(s_wifi_profiles));
    if (cfg_sta_has_ssid) {
        app_copy_string(s_wifi_profiles[write_index].ssid,
                        sizeof(s_wifi_profiles[write_index].ssid),
                        cfg_sta_ssid);
        app_copy_string(s_wifi_profiles[write_index].password,
                        sizeof(s_wifi_profiles[write_index].password),
                        cfg_sta_password);
        write_index++;
    }

    for (read_index = 0;
         read_index < stored_count && write_index < APP_WIFI_PROFILE_MAX;
         read_index++) {
        if (stored_profiles[read_index].ssid[0] == '\0') {
            continue;
        }
        if (cfg_sta_has_ssid &&
            strcmp(stored_profiles[read_index].ssid, cfg_sta_ssid) == 0) {
            continue;
        }
        s_wifi_profiles[write_index] = stored_profiles[read_index];
        write_index++;
    }

    s_wifi_profile_count = write_index;
    s_wifi_profiles_dirty = !loaded || revision != s_profiles_revision;
    s_profiles_empty = !s_wifi_profiles_dirty && write_index == 0;
    app_wifi_profiles_unlock();
}

static int app_wifi_find_best_rssi_for_profile(const char *ssid)
{
    int best_rssi = -128;
    uint16_t index;
    uint16_t scan_count;

    if (ssid == NULL || ssid[0] == '\0') {
        return -128;
    }
    app_wifi_runtime_lock();
    scan_count = s_wifi.scan_count;
    app_wifi_runtime_unlock();
    for (index = 0; index < scan_count; index++) {
        if (strcmp((const char *)S_WIFI_SCAN_RECORDS[index].ssid, ssid) != 0) {
            continue;
        }
        if (S_WIFI_SCAN_RECORDS[index].rssi > best_rssi) {
            best_rssi = S_WIFI_SCAN_RECORDS[index].rssi;
        }
    }
    return best_rssi;
}

static int app_wifi_select_best_profile_index(uint8_t exclude_mask)
{
    int best_index = -1;
    int best_rssi = -128;
    size_t index;
    size_t profile_count;
    size_t mask_bits;

    app_wifi_profiles_lock();
    profile_count = s_wifi_profile_count;
    app_wifi_profiles_unlock();
    mask_bits = APP_WIFI_PROFILE_ATTEMPTED_MASK_BITS;

    for (index = 0;
         index < profile_count && index < mask_bits;
         index++) {
        int rssi;
        const char *ssid;

        if ((exclude_mask & (1U << index)) != 0U) {
            continue;
        }
        app_wifi_profiles_lock();
        ssid = s_wifi_profiles[index].ssid;
        app_wifi_profiles_unlock();
        rssi = app_wifi_find_best_rssi_for_profile(ssid);
        if (rssi <= -128) {
            continue;
        }
        if (best_index < 0 || rssi > best_rssi || (rssi == best_rssi && (int)index < best_index)) {
            best_index = (int)index;
            best_rssi = rssi;
        }
    }
    return best_index;
}

static void app_wifi_handle_startup_sta_failure(const char *reason);
static bool app_wifi_schedule_connect_task(TickType_t delay_ticks, const char *caller);

/* Reason 8 alone cannot distinguish deliberate transitions from link loss. */
static const char *s_disconnect_intent;
static uint32_t s_intent_gen;

static void app_wifi_mark_disconnect(const char *intent)
{
    app_wifi_runtime_lock();
    s_disconnect_intent = intent;
    s_intent_gen = s_wifi.link_gen;
    app_wifi_runtime_unlock();
}

static void app_wifi_record_loss(uint8_t reason)
{
    uint32_t gen = app_wifi_link_generation();
    app_netcheck_result_t done = {0};
    if (gen) (void)app_netcheck_read_done(gen, &done);
    app_wifi_runtime_lock();
    if (s_wifi.link_gen == gen) {
        if (s_wifi.sta_connected || s_wifi.sta_has_ip) {
            s_wifi.last_link = (app_last_link_t){
                .generation = gen, .reason = reason,
                .uptime_ms = (uint32_t)app_wifi_now_ms(),
                .trigger = s_disconnect_intent && s_intent_gen == gen ?
                           s_disconnect_intent : "link_loss",
                .probe = done.probe,
            };
        }
        s_disconnect_intent = NULL;
        s_wifi.connected_ssid[0] = 0;
        s_wifi.connected_profile = -1;
        s_wifi.sta_connected = false;
        s_wifi.sta_has_ip = false;
        s_sta_connected_at_ms = 0;
        s_wifi.sta_ip[0] = 0;
        s_wifi.net_verified = false;
        s_wifi.sta_ip_conflict = APP_IP_CONFLICT_UNKNOWN;
        snprintf(s_wifi.net_verify_stage, sizeof(s_wifi.net_verify_stage), "none");
        s_wifi.link_gen++;
    }
    app_wifi_runtime_unlock();
    app_netcheck_cancel(gen);
}

/* 记录"实际连上的 SSID"。
 * 取 esp_wifi_sta_get_ap_info() 的关联结果而不是 s_wifi_active_profile_index：
 * fast_path 未在 profiles 里命中时 index 会保留上一次的值，直接暴露会误报。
 * connected_profile 按 SSID 反查下标，查不到即 -1（例如正式 SSID 不在 profiles 里）。 */
static void app_wifi_set_connected_ssid(const char *ssid)
{
    int matched = -1;
    size_t i;
    size_t count;

    if (ssid == NULL) {
        ssid = "";
    }

    app_wifi_profiles_lock();
    count = s_wifi_profile_count;
    for (i = 0; i < count; i++) {
        if (strcmp((const char *)s_wifi_profiles[i].ssid, ssid) == 0) {
            matched = (int)i;
            break;
        }
    }
    app_wifi_profiles_unlock();

    app_wifi_runtime_lock();
    app_copy_string(s_wifi.connected_ssid, sizeof(s_wifi.connected_ssid), ssid);
    s_wifi.connected_profile = matched;
    app_wifi_runtime_unlock();
}

static esp_err_t app_wifi_connect_profile_index(int profile_index)
{
    wifi_config_t sta_cfg = {0};
    esp_err_t err;
    size_t profile_count;
    int active_snapshot;
    bool same_profile;

    app_wifi_profiles_lock();
    profile_count = s_wifi_profile_count;
    active_snapshot = s_wifi_active_profile_index;
    app_wifi_profiles_unlock();

    if (profile_index < 0 || (size_t)profile_index >= profile_count) {
        return ESP_ERR_INVALID_ARG;
    }

    same_profile = (active_snapshot == profile_index);
    if (!same_profile) {
        app_wifi_profiles_lock();
        app_copy_fixed_bytes(sta_cfg.sta.ssid, sizeof(sta_cfg.sta.ssid),
                             s_wifi_profiles[profile_index].ssid);
        app_copy_fixed_bytes(sta_cfg.sta.password, sizeof(sta_cfg.sta.password),
                             s_wifi_profiles[profile_index].password);
        app_wifi_profiles_unlock();
        sta_cfg.sta.threshold.authmode =
            (strlen((const char *)sta_cfg.sta.password) >= 8) ? APP_WIFI_STA_AUTHMODE_MIN : WIFI_AUTH_OPEN;
        sta_cfg.sta.pmf_cfg.capable = true;
        sta_cfg.sta.pmf_cfg.required = false;
        sta_cfg.sta.scan_method = WIFI_ALL_CHANNEL_SCAN;
    }

    /* M1-A9:许可覆盖完整驱动区间(disconnect/set_config/connect),
     * 使 apply drain 等待整段操作,而不是仅最后一次 connect */
    if (!app_wifi_connect_begin("profile")) {
        s_wifi_sta_connecting = false;
        return ESP_ERR_INVALID_STATE;
    }
    app_wifi_mark_disconnect("profile_switch");
    esp_wifi_disconnect();
    if (!same_profile) {
        app_wifi_log_sta_cfg("connect_profile", &sta_cfg);
        err = esp_wifi_set_config(WIFI_IF_STA, &sta_cfg);
        if (err != ESP_OK) {
            s_wifi_sta_connecting = false;
            ESP_LOGE(TAG, "connect_profile: set sta config failed: %s", esp_err_to_name(err));
            app_wifi_connect_end("profile");
            return err;
        }
        app_wifi_profiles_lock();
        s_wifi_active_profile_index = profile_index;
        app_wifi_profiles_unlock();
    }
    app_wifi_runtime_lock();
    s_wifi.sta_retries = 0;
    app_wifi_runtime_unlock();
    s_wifi_sta_connecting = true;
    app_wifi_runtime_lock();
    app_copy_string(s_wifi.last_disconnect, sizeof(s_wifi.last_disconnect), "switching_profile");
    app_wifi_runtime_unlock();
    err = esp_wifi_connect();
    app_wifi_connect_end("profile");
    if (err != ESP_OK) {
        /* D1:同步失败没有断连事件,必须当场清零。 */
        s_wifi_sta_connecting = false;
        app_wifi_runtime_lock();
        app_copy_string(s_wifi.last_disconnect, sizeof(s_wifi.last_disconnect),
                        "connect_failed");
        app_wifi_runtime_unlock();
        ESP_LOGW(TAG, "connect_profile: esp_wifi_connect failed: %s",
                 esp_err_to_name(err));
    }
    return err;
}

static esp_err_t app_wifi_connect_best_saved_profile_impl(bool allow_fast_path,
                                                          bool allow_profile_scan)
{
    esp_err_t err;
    int profile_index;
    size_t profile_count;
    char sta_ssid_snapshot[33] = {0};
    char sta_password_snapshot[65] = {0};
    bool sta_has_ssid = false;
    bool formal_static = false;
    /* M1(评审):PMF 强制标记在此一次性取用并清零——无论 set_config/connect
     * 成败、是否回退扫描，都不会残留到下一次无关的 fast_path。 */
    bool pmf_force = s_wifi_pmf_force_required;

    s_wifi_pmf_force_required = false;

    app_wifi_load_saved_profiles();
    app_config_lock();
    if (s_config.sta_ssid[0] != '\0') {
        app_copy_string(sta_ssid_snapshot, sizeof(sta_ssid_snapshot), s_config.sta_ssid);
        app_copy_string(sta_password_snapshot, sizeof(sta_password_snapshot), s_config.sta_password);
        sta_has_ssid = true;
    }
    formal_static = (s_config.sta_use_static != 0);
    app_config_unlock();

    /* 静态 IP 与正式 SSID 绑定；即便调用方不允许 fast path，也必须先试正式配置。 */
    if (formal_static) {
        allow_fast_path = true;
    }
    /* 不允许 profile 扫描时,唯一能做的自动动作就是正式 SSID fast path;
     * 即使调用方没置 fast_path_pending 也强制尝试一次。 */
    if (!allow_profile_scan) {
        allow_fast_path = true;
    }

    if (allow_fast_path && sta_has_ssid) {
        wifi_config_t sta_cfg = {0};
        app_copy_fixed_bytes(sta_cfg.sta.ssid, sizeof(sta_cfg.sta.ssid), sta_ssid_snapshot);
        app_copy_fixed_bytes(sta_cfg.sta.password, sizeof(sta_cfg.sta.password), sta_password_snapshot);
        sta_cfg.sta.threshold.authmode =
            (strlen(sta_password_snapshot) >= 8) ? APP_WIFI_STA_AUTHMODE_MIN : WIFI_AUTH_OPEN;
        sta_cfg.sta.pmf_cfg.capable = true;
        sta_cfg.sta.pmf_cfg.required = pmf_force;   /* C3:PMF 消费(进入函数即清零,不泄漏) */
        sta_cfg.sta.scan_method = WIFI_FAST_SCAN;
        sta_cfg.sta.bssid_set = false;
        sta_cfg.sta.channel = 0;
        app_wifi_log_sta_cfg("fast_path", &sta_cfg);
        app_wifi_profiles_lock();
        profile_index = -1;
        if (s_wifi_profile_count > 0) {
            size_t i;
            for (i = 0; i < s_wifi_profile_count; i++) {
                if (strcmp((const char *)s_wifi_profiles[i].ssid, sta_ssid_snapshot) == 0) {
                    profile_index = (int)i;
                    break;
                }
            }
        }
        app_wifi_profiles_unlock();
        /* M1-A9:许可覆盖 disconnect/set_config/connect 全区间 */
        if (!app_wifi_connect_begin("fast_path")) {
            s_wifi_sta_connecting = false;
            return ESP_ERR_INVALID_STATE;
        }
        app_wifi_mark_disconnect("primary_retry");
        esp_wifi_disconnect();
        err = esp_wifi_set_config(WIFI_IF_STA, &sta_cfg);
        if (err == ESP_OK) {
            if (profile_index >= 0) {
                app_wifi_profiles_lock();
                s_wifi_active_profile_index = profile_index;
                app_wifi_profiles_unlock();
            }
            app_wifi_runtime_lock();
            s_wifi.sta_retries = 0;
            app_wifi_runtime_unlock();
            s_wifi_sta_connecting = true;
            app_wifi_runtime_lock();
            app_copy_string(s_wifi.last_disconnect, sizeof(s_wifi.last_disconnect), "fast_path");
            app_wifi_runtime_unlock();
            err = esp_wifi_connect();
            app_wifi_connect_end("fast_path");
            if (err == ESP_OK) {
                ESP_LOGI(TAG, "auto_connect: fast_path ssid=%s%s", sta_ssid_snapshot,
                         allow_profile_scan ? "" : " (formal-only, no scan)");
                return ESP_OK;
            }
            /* D1:同步失败没有后续断连事件,先清零再决定是否扫描回退。 */
            s_wifi_sta_connecting = false;
            ESP_LOGW(TAG, "fast_path connect failed: %s%s", esp_err_to_name(err),
                     allow_profile_scan ? ", fall back to scan" : " (formal-only)");
        } else {
            app_wifi_connect_end("fast_path");
            ESP_LOGW(TAG, "fast_path set_config failed: %s, fall back to scan", esp_err_to_name(err));
        }
    }

    if (formal_static) {
        /* 静态 IP 是给正式 SSID 的，不能扫描后切到另一个 profile：
         * 那会把 A 的静态地址套到 B 上（P0-4 的触发条件）。
         * fast path 失败时清掉 connecting，让 boot monitor 继续重试正式 SSID，
         * 而不是留下 true 后永久不调度。 */
        ESP_LOGW(TAG, "formal config uses static IP; skip saved-profile fallback (ssid=%s)",
                 sta_ssid_snapshot);
        s_wifi_sta_connecting = false;
        return ESP_ERR_INVALID_STATE;
    }

    if (!allow_profile_scan) {
        /* BLE 连接期间的降级路径:fast path 失败后不扫描 profile。
         * 必须清 connecting,否则 monitor 会永久等待一个不会到来的事件。 */
        s_wifi_sta_connecting = false;
        app_wifi_runtime_lock();
        app_copy_string(s_wifi.last_disconnect, sizeof(s_wifi.last_disconnect),
                        "ble_fast_path_failed");
        app_wifi_runtime_unlock();
        ESP_LOGW(TAG, "formal-only retry: saved-profile scan skipped (BLE connected)");
        return ESP_ERR_NOT_FOUND;
    }

    app_wifi_profiles_lock();
    profile_count = s_wifi_profile_count;
    app_wifi_profiles_unlock();
    if (profile_count == 0) {
        s_wifi_sta_connecting = false;
        app_wifi_runtime_lock();
        app_copy_string(s_wifi.last_disconnect, sizeof(s_wifi.last_disconnect), "no_saved_profile");
        app_wifi_runtime_unlock();
        ESP_LOGW(TAG, "no saved wifi profile: waiting for provisioning");
        return ESP_ERR_NOT_FOUND;
    }

    err = app_wifi_perform_scan();
    if (err != ESP_OK) {
        app_wifi_runtime_lock();
        app_copy_string(s_wifi.last_disconnect, sizeof(s_wifi.last_disconnect), "scan_failed");
        app_wifi_runtime_unlock();
        ESP_LOGW(TAG, "wifi scan failed (%s): cannot select saved AP", esp_err_to_name(err));
        return err;
    }

    for (;;) {
        uint8_t attempted_mask;
        app_wifi_profiles_lock();
        attempted_mask = s_wifi_attempted_mask;
        app_wifi_profiles_unlock();
        profile_index = app_wifi_select_best_profile_index(attempted_mask);
        if (profile_index < 0) {
            uint16_t scanned_snapshot;
            size_t pi;

            app_wifi_profiles_lock();
            s_wifi_attempted_mask = 0;
            app_wifi_profiles_unlock();
            app_wifi_runtime_lock();
            app_copy_string(s_wifi.last_disconnect, sizeof(s_wifi.last_disconnect), "no_saved_ap");
            scanned_snapshot = s_wifi.scan_count;
            app_wifi_runtime_unlock();
            /* 这是"设备看起来卡死"的最常见真因:一切正常,只是扫描里没有已存的 AP */
            ESP_LOGW(TAG, "no untried saved AP left (profiles=%u, scanned=%u): STA stays down",
                     (unsigned)profile_count, (unsigned)scanned_snapshot);
            /* 1.3-04:把"为什么连不上"变成可自证的一行日志 ——
             * 命中扫描:给出 rssi/auth 与阈值的比较(安全模式不兼容/信号弱一目了然);
             * 未命中:明确说明 AP 不在扫描表里(关机/隐藏/超出距离)。
             * 否则现场只看到 reason=210(NO_AP_FOUND_W_COMPAT_SECURITY),无法判断。 */
            app_wifi_profiles_lock();
            for (pi = 0; pi < s_wifi_profile_count; pi++) {
                const char *wanted = (const char *)s_wifi_profiles[pi].ssid;
                uint16_t si;
                bool seen_any = false;

                for (si = 0; si < scanned_snapshot; si++) {
                    const char *seen_ssid = NULL;
                    int8_t seen_rssi = 0;
                    uint8_t seen_auth = 0;

                    if (!app_wifi_scan_record_at(si, &seen_ssid, &seen_rssi, &seen_auth)) {
                        continue;
                    }
                    if (seen_ssid == NULL || strcmp(seen_ssid, wanted) != 0) {
                        continue;
                    }
                    seen_any = true;
                    {
                        char seen_bssid[18] = "";
                        size_t seen_pwd_len = strlen(s_wifi_profiles[pi].password);
                        uint8_t min_auth = (seen_pwd_len >= 8) ? (uint8_t)APP_WIFI_STA_AUTHMODE_MIN
                                                               : (uint8_t)WIFI_AUTH_OPEN;

                        (void)app_wifi_scan_record_bssid(si, seen_bssid, sizeof(seen_bssid));
                        ESP_LOGW(TAG,
                                 "  profile[%u] '%s' in scan: bssid=%s rssi=%d auth=%u(%s) "
                                 "pwd_len=%u min=%u(%s) -> %s",
                                 (unsigned)pi, wanted, seen_bssid, (int)seen_rssi,
                                 (unsigned)seen_auth, app_wifi_auth_name(seen_auth),
                                 (unsigned)seen_pwd_len, (unsigned)min_auth,
                                 app_wifi_auth_name(min_auth),
                                 (seen_pwd_len == 0)
                                     ? "PASSWORD EMPTY -> STA looks like an OPEN client (210)"
                                     : (seen_auth < min_auth)
                                           ? "SECURITY BELOW THRESHOLD, will not connect"
                                           : "compatible: check password or signal");
                    }
                }
                if (!seen_any) {
                    ESP_LOGW(TAG, "  profile[%u] '%s' NOT in scan (AP off / hidden / out of range?)",
                             (unsigned)pi, wanted);
                }
            }
            app_wifi_profiles_unlock();
            return ESP_ERR_NOT_FOUND;
        }
        err = app_wifi_connect_profile_index(profile_index);
        if (err == ESP_OK) {
            app_wifi_profiles_lock();
            /* pwd_len 用于核对"主配置 vs profile"是否一致(1.3-21:排查口令首字符丢失) */
            ESP_LOGI(TAG, "auto_connect: selected saved profile index=%d ssid=%s pwd_len=%u",
                     profile_index, s_wifi_profiles[profile_index].ssid,
                     (unsigned)strlen(s_wifi_profiles[profile_index].password));
            app_wifi_profiles_unlock();
            return ESP_OK;
        }
        app_wifi_profiles_lock();
        s_wifi_attempted_mask |= (uint8_t)(1U << profile_index);
        app_wifi_profiles_unlock();
    }
}

/* AUTO 唯一取得/释放点:内部实现全程持 AUTO(9 点覆盖表 #2) */
static esp_err_t app_wifi_connect_best_saved_profile(bool allow_fast_path,
                                                     bool allow_profile_scan)
{
    app_wifi_owner_act_t act = app_wifi_claim_auto("auto_connect");
    esp_err_t err;

    if (act != APP_WIFI_OWNER_ACT_ACCEPT) {
        /* 不触碰 STA:置 pending,monitor 在条件解除后重试 */
        app_wifi_runtime_lock();
        s_wifi_fast_path_pending = true;
        app_wifi_runtime_unlock();
        return ESP_ERR_INVALID_STATE;
    }
    if (s_wifi_pmf_required_pending) {
        /* C3:PMF 重试由本次 AUTO 以 fast_path + required=true 消费 */
        allow_fast_path = true;
        s_wifi_pmf_force_required = true;
        s_wifi_pmf_required_pending = false;
        ESP_LOGI(TAG, "pmf_retry consumed by %s", s_wifi_connect_task_caller);
    }
    err = app_wifi_connect_best_saved_profile_impl(allow_fast_path, allow_profile_scan);
    app_wifi_owner_release(APP_WIFI_OWNER_EV_RELEASE_AUTO, "auto_connect");
    return err;
}

static void app_wifi_connect_task_fn(void *arg)
{
    app_wifi_auto_task_arg_t *ta = (app_wifi_auto_task_arg_t *)arg;
    const char *caller = ta->caller;
    bool allow_fast_path = false;
    bool allow_profile_scan = true;
    app_wifi_owner_t owner;
    bool waiter;
    bool requested;

    if (ta->delay_ticks > 0) {
        vTaskDelay(ta->delay_ticks);
    }
    /* B5(第三轮):任务实际执行行——op/gen 为调度时捕获值(随任务参数传入,不重读) */
    ESP_LOGI(TAG, "auto_connect: task run caller=%s op=%s gen=%u delay_actual=%dms",
             caller, (ta->op_id[0] != '\0') ? ta->op_id : "-", (unsigned)ta->gen,
             (int)(app_wifi_now_ms() - ta->scheduled_ms));
    /* M1 R4:已排队任务延时结束后二次检查离线门控;被门控时直接退出,
     * 不改 s_wifi_sta_connecting,也不发起任何连接。 */
    if (app_wifi_connect_blocked()) {
        s_wifi_connect_task = NULL;
        vTaskDelete(NULL);
        return;
    }
    /* WIFI-OP-RESOURCE-RACE:延时期间可能有 tryconnect/cleanup 取得所有权。
     * 调度入口已过滤,这里再复核一次(关闭"调度后插入"的窗口)。 */
    app_wifi_tryconnect_state_lock();
    owner = s_wifi_owner.owner;
    waiter = s_wifi_owner.tryx_waiting;
    requested = s_wifi_owner.cleanup_requested;
    app_wifi_tryconnect_state_unlock();
    if (owner != APP_WIFI_OWNER_NONE || waiter || requested) {
        app_wifi_schedule_log_refused(caller,
                                      owner != APP_WIFI_OWNER_NONE ? "owner_busy" : "tryx_waiting",
                                      ta->op_id, ta->gen);
        app_wifi_runtime_lock();
        s_wifi_fast_path_pending = true;   /* 条件解除后由 monitor 重试 */
        app_wifi_runtime_unlock();
        s_wifi_connect_task = NULL;
        vTaskDelete(NULL);
        return;
    }
    app_wifi_runtime_lock();
    allow_fast_path = s_wifi_fast_path_pending;
    allow_profile_scan = !s_wifi_formal_only_pending;
    s_wifi_fast_path_pending = false;
    s_wifi_formal_only_pending = false;
    app_wifi_runtime_unlock();
    app_wifi_connect_best_saved_profile(allow_fast_path, allow_profile_scan);
    s_wifi_connect_task = NULL;
    vTaskDelete(NULL);
}

static void app_wifi_handle_startup_sta_failure(const char *reason)
{
    const char *effective_reason = reason;
    char buf_last_disconnect[sizeof(s_wifi.last_disconnect)];
    char buf_fallback_reason[sizeof(s_wifi.startup_fallback_reason)];

    app_wifi_runtime_lock();
    app_copy_string(buf_last_disconnect, sizeof(buf_last_disconnect), s_wifi.last_disconnect);
    app_wifi_runtime_unlock();
    if (buf_last_disconnect[0] != '\0' &&
        strcmp(buf_last_disconnect, "none") != 0 &&
        strcmp(buf_last_disconnect, "switching_profile") != 0) {
        effective_reason = buf_last_disconnect;
    }

    /* HTTP/Web 已删除:AP 没有配置通道。启动失败保持 STA,让 BLE 继续广播
     * 供小程序救援;不再自动切 AP,也不再把 net_mode 持久化为 AP。 */
    app_wifi_set_startup_fallback_reason(effective_reason != NULL ? effective_reason : "connect_timeout");
    app_wifi_stop_startup_connect_window();
    app_wifi_runtime_lock();
    app_copy_string(buf_fallback_reason, sizeof(buf_fallback_reason), s_wifi.startup_fallback_reason);
    app_copy_string(s_wifi.last_disconnect, sizeof(s_wifi.last_disconnect), buf_fallback_reason);
    app_wifi_runtime_unlock();
    ESP_LOGW(TAG, "STA startup failed (%s); staying in STA for BLE rescue (AP fallback disabled)",
             buf_fallback_reason);
}

/* Monitor alone publishes the actual chosen deadline. Consumers do not
 * sample unprotected 64-bit timer variables on the other ESP32 core. */
static void app_wifi_retry_snapshot(bool fallback, const char *mode, int64_t due)
{
    app_wifi_runtime_lock();
    s_wifi.retry = (app_wifi_retry_t){.fallback_allowed = fallback, .mode = mode, .due_ms = due};
    app_wifi_runtime_unlock();
}

static void app_wifi_boot_monitor_task_fn(void *arg)
{
    (void)arg;

    while (true) {
        int64_t now_ms = app_wifi_now_ms();
        bool startup_connect_active;
        bool sta_has_ip;
        bool sta_connected;
        bool sta_connecting;
        bool schedule_connect_now = false;
        bool handle_failure = false;
        int64_t deadline_ms;
        uint8_t net_mode;
        TaskHandle_t connect_task_snapshot;
        bool ble_connected;
        bool cfg_offline;

        app_config_lock();
        net_mode = s_config.net_mode;
        bool pinned = s_config.sta_use_static != 0;
        bool primary = s_config.sta_ssid[0] != 0;
        app_config_unlock();
        app_wifi_profiles_lock();
        bool empty = !primary && s_profiles_empty;
        bool fallback = app_net_can_fallback(s_wifi_profile_count, pinned, primary);
        app_wifi_profiles_unlock();
        app_wifi_runtime_lock();
        startup_connect_active = s_wifi.startup_connect_active;
        sta_has_ip = s_wifi.sta_has_ip;
        sta_connected = s_wifi.sta_connected;
        int64_t associated_at = s_sta_connected_at_ms;
        deadline_ms = s_wifi.startup_connect_deadline_ms;
        cfg_offline = s_wifi.cfg_offline;
        app_wifi_runtime_unlock();
        sta_connecting = s_wifi_sta_connecting;
        connect_task_snapshot = s_wifi_connect_task;
        /* D1 看门狗:只在没有用户 tryconnect/scan 占用时计时;
         * 标志 30s 没有被 connected/disconnected 事件回收就强制清零。 */
        if (!sta_connecting || app_wifi_tryconnect_is_active() || s_wifi_auto_connect_suspended) {
            s_wifi_connecting_since_ms = 0;
        } else if (s_wifi_connecting_since_ms == 0) {
            s_wifi_connecting_since_ms = now_ms;
        } else if (now_ms - s_wifi_connecting_since_ms >= APP_WIFI_CONNECT_STUCK_TIMEOUT_MS) {
            s_wifi_sta_connecting = false;
            s_wifi_connecting_since_ms = 0;
            s_wifi_rt_retry_at_ms = 0;
            s_wifi_startup_retry_at_ms = 0;
            s_wifi_ble_fast_retry_at_ms = 0;
            app_wifi_runtime_lock();
            app_copy_string(s_wifi.last_disconnect, sizeof(s_wifi.last_disconnect),
                            "connect_stuck");
            app_wifi_runtime_unlock();
            ESP_LOGW(TAG, "wifi connect watchdog: sta_connecting stuck >%lldms, cleared",
                     (long long)APP_WIFI_CONNECT_STUCK_TIMEOUT_MS);
            sta_connecting = false;
        }
        ble_connected = app_ble_gatts_connected();
        if (ble_connected != s_wifi_ble_was_connected) {
            s_wifi_ble_was_connected = ble_connected;
            s_wifi_ble_fast_retry_at_ms = 0;   /* 连接态跳变:重新计 120s */
            if (!ble_connected) {
                s_wifi_formal_only_pending = false;  /* 回到完整重试 */
            }
            ESP_LOGI(TAG, "ble fast retry: link %s, timer reset",
                     ble_connected ? "up" : "down");
        }

        /* No lease is a real access failure. Recheck under AUTO and never
         * interfere with a user trial, cleanup or application of new settings. */
        if (fallback && sta_connected && !sta_has_ip && associated_at &&
            now_ms - associated_at >= 15000 && !cfg_offline && !s_wifi_auto_connect_suspended &&
            app_wifi_claim_auto("dhcp_timeout") == APP_WIFI_OWNER_ACT_ACCEPT) {
            app_wifi_runtime_lock();
            bool expired = s_wifi.sta_connected && !s_wifi.sta_has_ip &&
                           associated_at == s_sta_connected_at_ms;
            if (expired) s_wifi.sta_retries = APP_WIFI_STA_RETRY_LIMIT;
            app_wifi_runtime_unlock();
            if (expired) {
                app_wifi_mark_disconnect("dhcp_timeout");
                esp_wifi_disconnect();
            }
            app_wifi_owner_release(APP_WIFI_OWNER_EV_RELEASE_AUTO, "dhcp_timeout");
        }
        bool primary_only = ble_connected && !fallback;
        if (empty && !sta_connected && !sta_has_ip) {
            if (startup_connect_active) app_wifi_stop_startup_connect_window();
        } else if (startup_connect_active && net_mode == NET_MODE_STA && !sta_has_ip) {
            if (now_ms >= deadline_ms) {
                handle_failure = true;
            } else if (!sta_connected &&
                       !sta_connecting &&
                       connect_task_snapshot == NULL &&
                       now_ms >= s_wifi_startup_retry_at_ms) {
                schedule_connect_now = true;
            }
        } else if (s_wifi_rt_armed && !startup_connect_active && net_mode == NET_MODE_STA &&
                   !sta_connected && !sta_has_ip && !sta_connecting &&
                   connect_task_snapshot == NULL &&
                   !app_wifi_tryconnect_is_active() &&
                   !s_wifi_auto_connect_suspended &&
                   !cfg_offline &&   /* M1 R2:离线门控,禁止 monitor 兜底重连 */
                   !primary_only) {
            /* 运行时断网兜底:复用 schedule_connect_task 单一入口(互斥自动生效),
             * 不在本循环里直接 esp_wifi_connect()。 */
            if (s_wifi_rt_retry_at_ms == 0 || now_ms >= s_wifi_rt_retry_at_ms) {
                int64_t backoff_ms = APP_WIFI_RUNTIME_RETRY_BACKOFF_MS[s_wifi_rt_retry_step];

                s_wifi_rt_retry_cycle += 1;
                ESP_LOGI(TAG, "runtime retry: cycle=%u step=%u backoff=%lldms",
                         (unsigned)s_wifi_rt_retry_cycle,
                         (unsigned)s_wifi_rt_retry_step,
                         (long long)backoff_ms);
                app_wifi_profiles_lock();
                /* During BLE recovery, scan untried alternatives first. A
                 * completed scan with no candidate resets the mask. */
                bool skip_failed = ble_connected && fallback && s_wifi_attempted_mask;
                if (!skip_failed) s_wifi_attempted_mask = 0;
                app_wifi_profiles_unlock();
                s_wifi_fast_path_pending = !skip_failed;
                s_wifi_formal_only_pending = false; /* 完整周期允许 profile 扫描 */
                app_wifi_schedule_connect_task(0, "monitor_runtime_retry");
                s_wifi_rt_retry_at_ms = now_ms + backoff_ms;
                if (s_wifi_rt_retry_step < APP_WIFI_RUNTIME_RETRY_STEPS - 1) {
                    s_wifi_rt_retry_step += 1;
                }
            }
        } else if (s_wifi_rt_armed && !startup_connect_active && net_mode == NET_MODE_STA &&
                   !sta_connected && !sta_has_ip && !sta_connecting &&
                   connect_task_snapshot == NULL &&
                   !app_wifi_tryconnect_is_active() &&
                   !s_wifi_auto_connect_suspended &&
                   !cfg_offline &&   /* M1 R2:离线门控,BLE 期间 120s 重试同样禁止 */
                   primary_only) {
            /* 单网络或静态 IP(2026-11-01):BLE 连接期间只试正式 SSID,不扫描
             * profile;120s 一次。解决"配置完忘了关小程序/蓝牙,AP 恢复后
             * 永久离线"——原门控把链路存在当成用户在场。 */
            if (s_wifi_ble_fast_retry_at_ms == 0) {
                s_wifi_ble_fast_retry_at_ms = now_ms + APP_WIFI_BLE_FAST_RETRY_MS;
                ESP_LOGI(TAG, "ble fast retry: first attempt in %lldms "
                              "(formal SSID only, no scan)",
                         (long long)APP_WIFI_BLE_FAST_RETRY_MS);
            } else if (now_ms >= s_wifi_ble_fast_retry_at_ms) {
                s_wifi_ble_fast_cycle += 1;
                ESP_LOGI(TAG, "ble fast retry: cycle=%u (formal SSID only, no scan)",
                         (unsigned)s_wifi_ble_fast_cycle);
                s_wifi_fast_path_pending = true;
                s_wifi_formal_only_pending = true;
                app_wifi_schedule_connect_task(0, "monitor_ble_fast");
                s_wifi_ble_fast_retry_at_ms = now_ms + APP_WIFI_BLE_FAST_RETRY_MS;
            }
        }
        if (handle_failure) {
            app_wifi_handle_startup_sta_failure("connect_timeout");
        } else if (schedule_connect_now) {
            app_wifi_schedule_connect_task(0, "monitor_startup");
            s_wifi_startup_retry_at_ms = now_ms + APP_WIFI_STA_STARTUP_RETRY_INTERVAL_MS;
        }
        bool paused = cfg_offline || net_mode != NET_MODE_STA ||
                      app_wifi_tryconnect_is_active() || s_wifi_auto_connect_suspended;
        const char *mode = paused ? "paused" : sta_has_ip ? "online" :
                           empty ? "waiting_config" : sta_connected ? "waiting_ip" :
                           (s_wifi_sta_connecting || s_wifi_connect_task) ? "connecting" :
                           startup_connect_active ? "startup" :
                           primary_only ? "primary_only" : "auto";
        int64_t due = 0;
        if (!paused && !empty && !sta_connected && !sta_has_ip &&
            !s_wifi_sta_connecting && !s_wifi_connect_task) {
            if (startup_connect_active) due = s_wifi_startup_retry_at_ms;
            else if (s_wifi_rt_armed) due = primary_only ? s_wifi_ble_fast_retry_at_ms :
                                                         s_wifi_rt_retry_at_ms;
        }
        app_wifi_retry_snapshot(fallback && !paused, mode, due);
        app_wifi_owner_monitor_tick();
        vTaskDelay(pdMS_TO_TICKS(1000));
    }
}

static void app_wifi_auto_connect_suspend(void)
{
    s_wifi_auto_connect_suspended = true;
}

static void app_wifi_auto_connect_resume(const char *caller)
{
    s_wifi_auto_connect_suspended = false;
    /* B5:resume 也要可追溯(评审要求覆盖 auto_connect_resume) */
    ESP_LOGI(TAG, "auto_connect: resume by %s", caller != NULL ? caller : "?");
}

static bool app_wifi_wait_connect_task_idle(uint32_t timeout_ms)
{
    int64_t deadline = app_wifi_now_ms() + (int64_t)timeout_ms;

    while (s_wifi_connect_task != NULL && app_wifi_now_ms() < deadline) {
        vTaskDelay(pdMS_TO_TICKS(20));
    }
    return s_wifi_connect_task == NULL;
}

/* 返回 true 表示调度请求已提交(任务创建成功);false=被门控/已存在/创建失败。
 * 首次调度失败不影响 apply 完成语义:窗口已建立,monitor 1s 内重试。 */
static bool app_wifi_schedule_connect_task(TickType_t delay_ticks, const char *caller)
{
    uint8_t net_mode;
    const char *reason = NULL;
    app_wifi_owner_t owner = APP_WIFI_OWNER_NONE;
    bool waiter = false;
    bool requested = false;

    if (caller == NULL) {
        caller = "unknown";
    }
    app_wifi_profiles_lock();
    bool empty = s_profiles_empty;
    app_wifi_profiles_unlock();
    if (empty) return false;
    if (s_wifi_auto_connect_suspended) {
        reason = "suspended";
    } else if (app_wifi_connect_blocked()) {
        reason = "offline";
    } else {
        app_wifi_tryconnect_state_lock();
        owner = s_wifi_owner.owner;
        waiter = s_wifi_owner.tryx_waiting;
        requested = s_wifi_owner.cleanup_requested;
        app_wifi_tryconnect_state_unlock();
        if (owner != APP_WIFI_OWNER_NONE || requested) {
            reason = "owner_busy";
        } else if (waiter) {
            reason = "tryx_waiting";   /* C1:等待者优先 */
        } else if (s_wifi_connect_task != NULL) {
            reason = "task_busy";
        }
    }
    if (reason == NULL) {
        app_config_lock();
        net_mode = s_config.net_mode;
        app_config_unlock();
        if (!app_network_mode_has_sta(net_mode)) {
            reason = "mode";
        }
    }
    {
        char active_op[24];

        app_wifi_tryconnect_state_lock();
        app_copy_string(active_op, sizeof(active_op), s_wifi_active_op_id);
        app_wifi_tryconnect_state_unlock();
        if (reason != NULL) {
            app_wifi_schedule_log_refused(caller, reason,
                                          (active_op[0] != '\0') ? active_op : NULL,
                                          app_wifi_link_generation());
            return false;
        }
        /* B5(第三轮):调度时刻打印;op/gen 一并捕获进任务参数(task run 行使用) */
        s_wifi_connect_task_caller = caller;
        app_copy_string(s_wifi_auto_task_arg.op_id, sizeof(s_wifi_auto_task_arg.op_id),
                        (active_op[0] != '\0') ? active_op : "-");
        s_wifi_auto_task_arg.gen = app_wifi_link_generation();
        s_wifi_auto_task_arg.scheduled_ms = app_wifi_now_ms();
        s_wifi_auto_task_arg.caller = caller;
        s_wifi_auto_task_arg.delay_ticks = delay_ticks;
        ESP_LOGI(TAG, "auto_connect: scheduled caller=%s delay=%ums owner=%s op=%s gen=%u",
                 caller, (unsigned)((uint32_t)delay_ticks * portTICK_PERIOD_MS),
                 app_wifi_owner_name(owner),
                 (active_op[0] != '\0') ? active_op : "-",
                 (unsigned)s_wifi_auto_task_arg.gen);
    }
    if (xTaskCreate(app_wifi_connect_task_fn, "wifi_auto_connect", 4096,
                    (void *)&s_wifi_auto_task_arg, 5, &s_wifi_connect_task) != pdPASS) {
        s_wifi_connect_task = NULL;
        ESP_LOGE(TAG, "Failed to create Wi-Fi auto-connect task");
        return false;
    }
    return true;
}

/* STA 断连原因码 → 可读名。
 * 覆盖外场最常见的失败:NO_AP_FOUND / 4WAY_HANDSHAKE_TIMEOUT(=口令错) / AUTH_FAIL 等。 */
static const char *app_wifi_reason_name(uint8_t reason)
{
    switch (reason) {
    case 1:   return "UNSPECIFIED";
    case 2:   return "AUTH_EXPIRE";
    case 3:   return "AUTH_LEAVE";
    case 4:   return "ASSOC_EXPIRE";
    case 5:   return "ASSOC_TOOMANY";
    case 6:   return "NOT_AUTHED";
    case 7:   return "NOT_ASSOCED";
    case 8:   return "ASSOC_LEAVE";
    case 9:   return "ASSOC_NOT_AUTHED";
    case 15:  return "4WAY_HANDSHAKE_TIMEOUT";
    case 16:  return "GROUP_KEY_UPDATE_TIMEOUT";
    case 17:  return "IE_IN_4WAY_DIFFERS";
    case 200: return "BEACON_TIMEOUT";
    case 201: return "NO_AP_FOUND";
    case 202: return "AUTH_FAIL";
    case 203: return "ASSOC_FAIL";
    case 204: return "HANDSHAKE_TIMEOUT";
    case 205: return "CONNECTION_FAIL";
    case 206: return "AP_TSF_RESET";
    case 207: return "ROAMING";
    case 208: return "ASSOC_COMEBACK_TIMEOUT";
    case 209: return "SA_QUERY_TIMEOUT";
    case 210: return "NO_AP_FOUND_W_COMPAT_SECURITY";   /* 1.3-04 实测命中:安全模式与阈值不兼容 */
    case 211: return "NO_AP_FOUND_IN_AUTHMODE_THRESHOLD";
    case 212: return "NO_AP_FOUND_IN_RSSI_THRESHOLD";
    default:  return "OTHER";
    }
}

/* 扫描所见的 AP 安全模式 → 可读名(1.3-04:让"为什么不兼容"一眼可读) */
static const char *app_wifi_auth_name(uint8_t auth)
{
    switch (auth) {
    case WIFI_AUTH_OPEN:            return "OPEN";
    case WIFI_AUTH_WEP:             return "WEP";
    case WIFI_AUTH_WPA_PSK:         return "WPA";
    case WIFI_AUTH_WPA2_PSK:        return "WPA2";
    case WIFI_AUTH_WPA_WPA2_PSK:    return "WPA/WPA2";
    case WIFI_AUTH_WPA2_ENTERPRISE: return "WPA2-ENT";
    case WIFI_AUTH_WPA3_PSK:        return "WPA3";
    case WIFI_AUTH_WPA2_WPA3_PSK:   return "WPA2/WPA3";
    default:                        return "OTHER";
    }
}

/* 打印"我们实际在要求什么"——排查 210 时与扫描到的 auth 直接对照(1.3-21) */
static void app_wifi_log_sta_cfg(const char *where, const wifi_config_t *cfg)
{
    ESP_LOGI(TAG, "%s: ssid='%s' pwd_len=%u threshold=%u(%s) pmf(capable=%d,required=%d) scan=%u",
             where,
             (const char *)cfg->sta.ssid,
             (unsigned)strlen((const char *)cfg->sta.password),
             (unsigned)cfg->sta.threshold.authmode,
             app_wifi_auth_name((uint8_t)cfg->sta.threshold.authmode),
             (int)cfg->sta.pmf_cfg.capable,
             (int)cfg->sta.pmf_cfg.required,
             (unsigned)cfg->sta.scan_method);
}

/* 210 兜底:AP 要求 PMF(802.11w)时首轮 required=false 会连不上,带 required=true 再试一次 */
static esp_err_t app_wifi_retry_with_pmf_required(void)
{
    wifi_config_t sta_cfg = {0};
    esp_err_t err;

    app_config_lock();
    app_copy_fixed_bytes(sta_cfg.sta.ssid, sizeof(sta_cfg.sta.ssid), s_config.sta_ssid);
    app_copy_fixed_bytes(sta_cfg.sta.password, sizeof(sta_cfg.sta.password), s_config.sta_password);
    app_config_unlock();

    if (sta_cfg.sta.ssid[0] == '\0' || sta_cfg.sta.password[0] == '\0') {
        ESP_LOGW(TAG, "PMF retry skipped: empty sta_ssid/sta_password in config");
        return ESP_ERR_INVALID_STATE;
    }
    sta_cfg.sta.threshold.authmode =
        (strlen((const char *)sta_cfg.sta.password) >= 8) ? APP_WIFI_STA_AUTHMODE_MIN : WIFI_AUTH_OPEN;
    sta_cfg.sta.pmf_cfg.capable = true;
    sta_cfg.sta.pmf_cfg.required = true;
    sta_cfg.sta.scan_method = WIFI_ALL_CHANNEL_SCAN;

    /* M1-A9:许可在 set_config 之前取得,覆盖配置写入与连接 */
    if (!app_wifi_connect_begin("pmf_retry")) {
        return ESP_ERR_INVALID_STATE;
    }
    app_wifi_log_sta_cfg("pmf_required_retry", &sta_cfg);
    err = esp_wifi_set_config(WIFI_IF_STA, &sta_cfg);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "PMF retry set_config failed: %s", esp_err_to_name(err));
        app_wifi_connect_end("pmf_retry");
        return err;
    }
    err = esp_wifi_connect();
    app_wifi_connect_end("pmf_retry");
    return err;
}

static app_wifi_try_match_t app_wifi_tryconnect_match_locked(const uint8_t *ssid,
                                                            uint8_t ssid_len,
                                                            const uint8_t *bssid)
{
    bool have_identity = false;
    bool ssid_match = false;
    bool bssid_match = false;
    bool bssid_nonzero = false;
    bool bssid_conflict = false;
    size_t i;

    if (ssid != NULL && ssid_len > 0) {
        have_identity = true;
        if (ssid_len == s_tryconnect_candidate_ssid_len &&
            memcmp(ssid, s_tryconnect_candidate_ssid, ssid_len) == 0) {
            ssid_match = true;
        }
    }
    if (bssid != NULL) {
        for (i = 0; i < 6; i++) {
            if (bssid[i] != 0) {
                bssid_nonzero = true;
                break;
            }
        }
        if (bssid_nonzero) {
            have_identity = true;
            if (s_tryconnect_candidate_bssid_valid) {
                if (memcmp(bssid, s_tryconnect_candidate_bssid, 6) == 0) {
                    bssid_match = true;
                } else {
                    bssid_conflict = true;
                }
            }
        }
    }

    /* BSSID 是更强的归属证据：同一 SSID 的不同 BSSID 不能因 SSID 相同
     * 就被认领为候选；信息冲突时按 UNKNOWN 处理，不终结候选。 */
    if (bssid_conflict) {
        return ssid_match ? APP_WIFI_TRY_MATCH_UNKNOWN : APP_WIFI_TRY_MATCH_OLD;
    }
    if (ssid_match || bssid_match) {
        return APP_WIFI_TRY_MATCH_CANDIDATE;
    }
    if (have_identity) {
        return APP_WIFI_TRY_MATCH_OLD;
    }
    return APP_WIFI_TRY_MATCH_UNKNOWN;
}

static app_wifi_try_result_t app_wifi_tryconnect_classify_reason(uint8_t reason)
{
    switch (reason) {
    case 15:  /* 4WAY_HANDSHAKE_TIMEOUT */
    case 202: /* AUTH_FAIL */
    case 2:   /* AUTH_EXPIRE */
        return APP_WIFI_TRY_WRONG_PASSWORD;
    case 201: /* NO_AP_FOUND */
    case 203: /* ASSOC_FAIL */
        return APP_WIFI_TRY_AP_NOT_FOUND;
    default:
        return APP_WIFI_TRY_CONNECT_FAILED;
    }
}

/* 返回 true 表示该事件已由 tryconnect 生命周期消费，普通重连逻辑必须跳过。 */
static bool app_wifi_tryconnect_on_disconnected(const wifi_event_sta_disconnected_t *event)
{
    bool handled = false;
    bool old_event = false;
    bool candidate_lost = false;
    bool done_event = false;
    bool unknown_event = false;
    app_wifi_try_phase_t phase;
    app_wifi_try_result_t result = APP_WIFI_TRY_CONNECT_FAILED;
    EventGroupHandle_t events;

    app_wifi_tryconnect_state_lock();
    phase = s_tryconnect_phase;
    events = s_tryconnect_events;
    if (s_tryconnect_active && phase != APP_WIFI_TRY_PHASE_IDLE) {
        handled = true;
        switch (phase) {
        case APP_WIFI_TRY_PHASE_PRE_SCAN:
        case APP_WIFI_TRY_PHASE_CLEANUP_OLD:
        case APP_WIFI_TRY_PHASE_WAIT_OLD_DISCONNECT:
            /* 候选连接尚未启动：所有断连都只能属于旧生命周期。 */
            old_event = true;
            break;
        case APP_WIFI_TRY_PHASE_CANDIDATE_STARTING:
            /* 候选配置/启动窗口：不接受成功，也不接受失败。 */
            break;
        case APP_WIFI_TRY_PHASE_CANDIDATE_CONNECTING: {
#ifdef APP_C1_TEST_HOOKS
            if (s_wifi_test_ignore_candidate_disc) {
                /* 测试构建：模拟候选失败事件永不进入，走纯 timeout。 */
                break;
            }
#endif
            app_wifi_try_match_t match = app_wifi_tryconnect_match_locked(
                event->ssid, event->ssid_len, event->bssid);
            if (match == APP_WIFI_TRY_MATCH_CANDIDATE) {
                result = app_wifi_tryconnect_classify_reason(event->reason);
                s_tryconnect_result = result;
                s_tryconnect_phase = APP_WIFI_TRY_PHASE_DONE;
                done_event = true;
            } else if (match == APP_WIFI_TRY_MATCH_UNKNOWN) {
                unknown_event = true;
            }
            /* 旧 AP/信息不足的事件不写候选结果；候选失败/超时仍由
             * 真实候选事件或上层 timeout 收敛。 */
            break;
        }
        case APP_WIFI_TRY_PHASE_DONE:
            candidate_lost = app_wifi_tryconnect_match_locked(event->ssid, event->ssid_len,
                                                              event->bssid) == APP_WIFI_TRY_MATCH_CANDIDATE;
            break;
        default:
            break;
        }
    }
    app_wifi_tryconnect_state_unlock();

    /* A late unrelated disconnect must not invalidate a verified candidate. */
    if (old_event || done_event || candidate_lost) app_wifi_record_loss(event->reason);
    if (old_event) {
        ESP_LOGI(TAG, "tryconnect: old disconnect consumed reason=%d(%s)",
                 event->reason, app_wifi_reason_name(event->reason));
    }
    if (done_event) {
        ESP_LOGI(TAG, "tryconnect failed: reason=%d(%s)",
                 event->reason, app_wifi_reason_name(event->reason));
    } else if (unknown_event) {
        ESP_LOGW(TAG, "tryconnect: unowned disconnect ignored reason=%d(%s)",
                 event->reason, app_wifi_reason_name(event->reason));
    }
    if (events != NULL && old_event) {
        xEventGroupSetBits(events, APP_WIFI_TRY_OLD_DISC_BIT);
    }
    if (events != NULL && done_event) {
        xEventGroupSetBits(events, APP_WIFI_TRY_DONE_BIT);
    }
    return handled;
}

static bool app_wifi_tryconnect_on_connected(const wifi_event_sta_connected_t *event)
{
    bool handled = false;
    bool done_event = false;
    bool need_dhcp = false;
    EventGroupHandle_t events;

    app_wifi_tryconnect_state_lock();
    events = s_tryconnect_events;
    if (s_tryconnect_active && s_tryconnect_phase != APP_WIFI_TRY_PHASE_IDLE) {
        handled = true;
        if (s_tryconnect_phase == APP_WIFI_TRY_PHASE_CANDIDATE_CONNECTING &&
            app_wifi_tryconnect_match_locked(event->ssid, event->ssid_len,
                                             event->bssid) == APP_WIFI_TRY_MATCH_CANDIDATE) {
            s_tryconnect_associated = true;
            if (!s_tryconnect_require_ip) {
                s_tryconnect_result = APP_WIFI_TRY_OK;
                s_tryconnect_phase = APP_WIFI_TRY_PHASE_DONE;
                done_event = true;
            } else {
                need_dhcp = true;
            }
        }
    }
    app_wifi_tryconnect_state_unlock();

    if (need_dhcp) {
        esp_err_t stop_err = esp_netif_dhcpc_stop(s_sta_netif);
        esp_err_t start_err;

        if (stop_err != ESP_OK && stop_err != ESP_ERR_ESP_NETIF_DHCP_ALREADY_STOPPED) {
            ESP_LOGW(TAG, "tryconnect: dhcpc_stop: %s", esp_err_to_name(stop_err));
        }
        start_err = esp_netif_dhcpc_start(s_sta_netif);
        if (start_err != ESP_OK && start_err != ESP_ERR_ESP_NETIF_DHCP_ALREADY_STARTED) {
            ESP_LOGW(TAG, "tryconnect: dhcpc_start: %s", esp_err_to_name(start_err));
        }
    }
    if (events != NULL && done_event) {
        xEventGroupSetBits(events, APP_WIFI_TRY_DONE_BIT);
    }
    return handled;
}

static bool app_wifi_tryconnect_on_got_ip(const wifi_ap_record_t *test_ap)
{
    bool handled = false;
    bool candidate_wait = false;
    bool done_event = false;
    bool have_ap = false;
    EventGroupHandle_t events;
    wifi_ap_record_t ap_info;

    app_wifi_tryconnect_state_lock();
    events = s_tryconnect_events;
    if (s_tryconnect_active && s_tryconnect_phase != APP_WIFI_TRY_PHASE_IDLE) {
        handled = true;
        candidate_wait = (s_tryconnect_phase == APP_WIFI_TRY_PHASE_CANDIDATE_CONNECTING &&
                          s_tryconnect_require_ip);
    }
    app_wifi_tryconnect_state_unlock();

    if (candidate_wait) {
#ifdef APP_C1_TEST_HOOKS
        if (s_wifi_test_got_ip_query_fail) {
            /* 测试构建：模拟 esp_wifi_sta_get_ap_info() 失败。 */
            s_wifi_test_got_ip_query_fail = false;
        } else
#endif
        if (test_ap != NULL) {
            ap_info = *test_ap;
            have_ap = true;
        } else if (esp_wifi_sta_get_ap_info(&ap_info) == ESP_OK) {
            have_ap = true;
        }
    }
    if (have_ap) {
        bool local = false;
        size_t ssid_len = strlen((const char *)ap_info.ssid);

        app_wifi_tryconnect_state_lock();
        if (s_tryconnect_active &&
            s_tryconnect_phase == APP_WIFI_TRY_PHASE_CANDIDATE_CONNECTING &&
            s_tryconnect_require_ip &&
            app_wifi_tryconnect_match_locked(ap_info.ssid, (uint8_t)ssid_len,
                                             ap_info.bssid) == APP_WIFI_TRY_MATCH_CANDIDATE) {
            local = s_tryconnect_wifi_only;
            s_tryconnect_associated = true;
            s_tryconnect_result = APP_WIFI_TRY_OK;
            s_tryconnect_phase = APP_WIFI_TRY_PHASE_DONE;
            done_event = true;
        }
        app_wifi_tryconnect_state_unlock();
        if (done_event) {
            /* DEF-NET-001:试用路径补写运行态真值 —— 候选此刻确实持有 IP。
             * 不写的话 app_mqtt_apply_config 因 !sta_has_ip 拒启(mqtt.c),
             * netcheck 的 MQTT 阶段无从谈起。注意(P3,预期行为):trial 存续
             * 期间状态页会显示"已连候选 AP";trial 结束(提交或回滚)后由
             * 既有断连/restart 路径覆盖。
             * 位置约束:必须在 DONE 置位之后、事件位 SetBits 之前(worker 看到
             * OK 即开始 teardown);且不得持 tryconnect_state_lock(锁序:
             * 该锁从不嵌套 runtime/profiles 锁)。 */
            esp_netif_ip_info_t ip_info = {0};
            uint32_t link_gen;

            app_wifi_runtime_lock();
            s_wifi.sta_connected = true;
            s_wifi.sta_has_ip = true;
            s_wifi.sta_ip_conflict = APP_IP_CONFLICT_UNKNOWN;
            s_wifi.link_gen++;
            s_wifi.net_verified = false;
            snprintf(s_wifi.net_verify_stage, sizeof(s_wifi.net_verify_stage), "none");
            link_gen = s_wifi.link_gen;
            app_wifi_runtime_unlock();
            if (s_sta_netif != NULL &&
                esp_netif_get_ip_info(s_sta_netif, &ip_info) == ESP_OK) {
                app_set_sta_ip_strings(&ip_info);
            }
            app_wifi_set_connected_ssid((const char *)ap_info.ssid);
            app_wifi_tryconnect_state_lock();
            s_trial_verify_gen = link_gen;
            app_wifi_tryconnect_state_unlock();
            if (!local && app_netcheck_start(link_gen) != ESP_OK) {
                ESP_LOGW(TAG, "netcheck start failed gen=%u (trial)", link_gen);
            }
        }
    }
    /* 查询失败/归属不明：不判成功也不判失败，继续等待有效事件或 timeout。 */
    if (events != NULL && done_event) {
        xEventGroupSetBits(events, APP_WIFI_TRY_DONE_BIT);
    }
    return handled;
}

#ifdef APP_C1_TEST_HOOKS
static bool app_wifi_test_parse_bssid(const char *text, uint8_t out[6])
{
    unsigned int b0, b1, b2, b3, b4, b5;

    if (text == NULL || text[0] == '\0') {
        memset(out, 0, 6);
        return true;
    }
    if (sscanf(text, "%2x:%2x:%2x:%2x:%2x:%2x",
               &b0, &b1, &b2, &b3, &b4, &b5) != 6) {
        memset(out, 0, 6);
        return false;
    }
    out[0] = (uint8_t)b0;
    out[1] = (uint8_t)b1;
    out[2] = (uint8_t)b2;
    out[3] = (uint8_t)b3;
    out[4] = (uint8_t)b4;
    out[5] = (uint8_t)b5;
    return true;
}

esp_err_t app_wifi_test_inject_event(const char *kind, const char *ssid,
                                     const char *bssid, int reason)
{
    uint8_t bssid_bytes[6];
    bool handled = false;

    if (kind == NULL || !app_wifi_test_parse_bssid(bssid, bssid_bytes)) {
        return ESP_ERR_INVALID_ARG;
    }
    if (strcmp(kind, "connected") == 0) {
        wifi_event_sta_connected_t event = {0};
        size_t len = ssid != NULL ? strlen(ssid) : 0;

        if (len > sizeof(event.ssid)) {
            len = sizeof(event.ssid);
        }
        memcpy(event.ssid, ssid != NULL ? ssid : "", len);
        event.ssid_len = (uint8_t)len;
        memcpy(event.bssid, bssid_bytes, sizeof(event.bssid));
        handled = app_wifi_tryconnect_on_connected(&event);
    } else if (strcmp(kind, "disconnected") == 0) {
        wifi_event_sta_disconnected_t event = {0};
        size_t len = ssid != NULL ? strlen(ssid) : 0;

        if (len > sizeof(event.ssid)) {
            len = sizeof(event.ssid);
        }
        memcpy(event.ssid, ssid != NULL ? ssid : "", len);
        event.ssid_len = (uint8_t)len;
        memcpy(event.bssid, bssid_bytes, sizeof(event.bssid));
        event.reason = (uint8_t)reason;
        handled = app_wifi_tryconnect_on_disconnected(&event);
    } else if (strcmp(kind, "got_ip") == 0) {
        wifi_ap_record_t ap = {0};
        size_t len = ssid != NULL ? strlen(ssid) : 0;

        if (len > sizeof(ap.ssid) - 1) {
            len = sizeof(ap.ssid) - 1;
        }
        memcpy(ap.ssid, ssid != NULL ? ssid : "", len);
        memset(ap.bssid, 0, sizeof(ap.bssid));
        memcpy(ap.bssid, bssid_bytes, sizeof(ap.bssid));
        handled = app_wifi_tryconnect_on_got_ip(&ap);
    } else if (strcmp(kind, "got_ip_query_fail") == 0) {
        s_wifi_test_got_ip_query_fail = true;
        handled = app_wifi_tryconnect_on_got_ip(NULL);
        s_wifi_test_got_ip_query_fail = false;
    } else if (strcmp(kind, "got_ip_query_fail_suppress") == 0) {
        s_wifi_test_ignore_candidate_disc = true;
        s_wifi_test_got_ip_query_fail = true;
        handled = app_wifi_tryconnect_on_got_ip(NULL);
        s_wifi_test_got_ip_query_fail = false;
    } else {
        return ESP_ERR_INVALID_ARG;
    }
    return handled ? ESP_OK : ESP_ERR_INVALID_STATE;
}
#endif

static void app_wifi_event_handler(void *arg, esp_event_base_t event_base, int32_t event_id, void *event_data)
{
    (void)arg;

    if (event_base == WIFI_EVENT) {
        switch (event_id) {
        case WIFI_EVENT_STA_START: {
            bool await_start = false;
            uint32_t await_gen = 0;
            uint32_t evt_gen_snapshot;
            bool evt_await_snapshot;
            int evt_probed;
            uint32_t evt_consumed_snapshot;
            uint32_t evt_completed_snapshot;

            app_wifi_runtime_lock();
            evt_gen_snapshot = s_wifi_apply_start_gen;
            evt_await_snapshot = s_wifi_apply_await_start;
            evt_consumed_snapshot = s_wifi_apply_start_consumed_gen;
            evt_completed_snapshot = s_wifi_apply_start_completed_gen;
            evt_probed = (evt_gen_snapshot != 0 &&
                          evt_gen_snapshot == s_wifi_probe_completed_gen);
            app_wifi_runtime_unlock();
            /* P1:带 await/consumed/completed 快照 —— 迟到事件会被记成
             * 当前代号,只有 "await=0" 才能说明它是上一代的遗留事件。 */
            ESP_LOGI(TAG, "sta_start_evt gen=%u await=%d consumed=%u completed=%u probed=%d",
                     (unsigned)evt_gen_snapshot, (int)evt_await_snapshot,
                     (unsigned)evt_consumed_snapshot, (unsigned)evt_completed_snapshot,
                     (int)evt_probed);
            if (evt_probed) {
                /* 本代已由探测收尾(连接已调度/已建立):迟到事件不得再开窗口,
                 * 否则会把 run 态打断成 init 重连。 */
                ESP_LOGW(TAG, "sta_start_evt gen=%u ignored (probe completed this gen)",
                         (unsigned)evt_gen_snapshot);
                break;
            }

            app_wifi_profiles_lock();
            s_wifi_attempted_mask = 0;
            app_wifi_profiles_unlock();

            /* A8:本次 apply 等待的 START —— 释放门控/hold 并开窗口,
             * 释放与窗口逻辑同点执行,避免事件先于释放被 R5 吞掉。 */
            app_wifi_runtime_lock();
            await_start = s_wifi_apply_await_start;
            await_gen = s_wifi_apply_start_gen;
            if (await_start) {
                /* 消费与完成标记同一临界区:超时侧不会看到"已消费未完成" */
                s_wifi_apply_await_start = false;
                s_wifi_apply_start_consumed_gen = await_gen;
            }
            app_wifi_runtime_unlock();
            if (await_start) {
                bool sched_ok;
                ESP_LOGI(TAG, "apply_start_released gen=%u", (unsigned)await_gen);
                /* 顺序(A8-r10):先建立启动窗口状态(此时门控仍关闭,任何
                 * 已排队任务都无法取得许可),再释放 gate/hold,最后调度;
                 * 保证许可释放后不会出现"窗口尚未就绪"的连接。 */
                app_wifi_start_startup_connect_window();
                app_wifi_offline_gate_clear_if_set();
                app_wifi_apply_hold_clear();
                sched_ok = app_wifi_schedule_connect_task(0, "apply_start_released");
                if (!sched_ok) {
                    /* 窗口已建立;monitor 会在 1s 内重试首次调度 */
                    ESP_LOGW(TAG, "first schedule deferred to monitor (gen=%u)",
                             (unsigned)await_gen);
                }
                /* 完成标记 = 窗口已建立 + 首次调度已尝试;在通知之前置位,
                 * 保证等待方看到 bit 时 completed_gen 已可见。 */
                app_wifi_runtime_lock();
                s_wifi_apply_start_completed_gen = await_gen;
                app_wifi_runtime_unlock();
                if (s_wifi_start_events != NULL) {
                    xEventGroupSetBits(s_wifi_start_events, APP_WIFI_START_EVENT_BIT);
                }
#ifdef APP_WIFI_FAULT_INJECT
                {
                    bool hook_active;
                    uint32_t hook_consumed;
                    uint32_t hook_completed;

                    portENTER_CRITICAL(&s_wifi_hook_mux);
                    hook_active = s_wifi_hook.active;
                    portEXIT_CRITICAL(&s_wifi_hook_mux);
                    app_wifi_runtime_lock();
                    hook_consumed = s_wifi_apply_start_consumed_gen;
                    hook_completed = s_wifi_apply_start_completed_gen;
                    app_wifi_runtime_unlock();
                    if (hook_active) {
                        ESP_LOGI(TAG, "hook_sta_start t=%lldms gen=%u consumed=%u completed=%u",
                                 (long long)app_wifi_now_ms(), (unsigned)await_gen,
                                 (unsigned)hook_consumed, (unsigned)hook_completed);
                    }
                }
#endif
                break;
            }

            /* M1 R5:离线门控下 STA_START 只记录,不开 90s 窗口、不调度连接
             * (受控恢复走 apply 链,由 offline_gate_clear 显式放行)。 */
            if (app_wifi_connect_blocked()) {
                ESP_LOGI(TAG, "offline gate: STA_START ignored");
                break;
            }
            app_wifi_start_startup_connect_window();
            app_wifi_schedule_connect_task(0, "sta_start");
            break;
        }
        case WIFI_EVENT_STA_CONNECTED: {
            bool use_static = false;
            wifi_ap_record_t ap_info;

            /* M1 R5:离线门控下迟到的关联事件只记录,不改运行态、不动 DHCP。 */
            if (app_wifi_connect_blocked()) {
                ESP_LOGI(TAG, "offline gate: STA_CONNECTED ignored");
                break;
            }

            /* 运行态 SSID 以实际关联结果为准：试连与自动回退都能如实反映 */
            if (esp_wifi_sta_get_ap_info(&ap_info) == ESP_OK) {
                app_wifi_set_connected_ssid((const char *)ap_info.ssid);
            }

            /* 试连验证:只有明确匹配当前候选 SSID/BSSID 的事件才可改结果。 */
            if (app_wifi_tryconnect_on_connected(
                    (const wifi_event_sta_connected_t *)event_data)) {
                break;
            }

            app_wifi_runtime_lock();
            s_wifi.sta_connected = true;
            s_sta_connected_at_ms = app_wifi_now_ms();
            s_wifi.sta_retries = 0;
            app_copy_string(s_wifi.last_disconnect, sizeof(s_wifi.last_disconnect), "none");
            app_wifi_runtime_unlock();
            s_wifi_sta_connecting = false;
            s_wifi_startup_retry_at_ms = app_wifi_now_ms() + APP_WIFI_STA_STARTUP_RETRY_INTERVAL_MS;

            app_config_lock();
            use_static = s_config.sta_use_static;
            app_config_unlock();

            if (use_static) {
                /* 静态 IP 已在 apply_wifi_config 时写入 netif,连接后无需再动 DHCP;
                 * IP_EVENT_STA_GOT_IP 仍会用该 IP 触发。 */
                ESP_LOGI(TAG, "STA_CONNECTED: static ip mode (connected at t=%lldms)",
                         (long long)s_sta_connected_at_ms);
            } else {
                esp_err_t stop_err = esp_netif_dhcpc_stop(s_sta_netif);
                if (stop_err != ESP_OK && stop_err != ESP_ERR_ESP_NETIF_DHCP_ALREADY_STOPPED) {
                    ESP_LOGW(TAG, "STA_CONNECTED: dhcpc_stop: %s", esp_err_to_name(stop_err));
                }
                esp_err_t start_err = esp_netif_dhcpc_start(s_sta_netif);
                if (start_err != ESP_OK && start_err != ESP_ERR_ESP_NETIF_DHCP_ALREADY_STARTED) {
                    ESP_LOGW(TAG, "STA_CONNECTED: dhcpc_start: %s", esp_err_to_name(start_err));
                }
                ESP_LOGI(TAG, "STA_CONNECTED: dhcpc restarted (connected at t=%lldms)",
                         (long long)s_sta_connected_at_ms);
            }
            break;
        }
        case WIFI_EVENT_SCAN_DONE: {
            /* R-SCAN-3:非阻塞扫描的完成信号(perform_scan_impl 有界等待) */
            if (s_scan_done_sem != NULL) {
                xSemaphoreGive(s_scan_done_sem);
            }
            break;
        }
        case WIFI_EVENT_STA_DISCONNECTED: {
            wifi_event_sta_disconnected_t *disconnected = event_data;
            uint8_t sta_retries_snapshot;
            int active_profile_snapshot;
            uint8_t net_mode_snapshot;
            bool need_schedule_connect = false;
            bool do_retry_direct = false;

            /* 试连验证:旧链路断开不能终结候选;只有候选 SSID/BSSID
             * 明确匹配的事件才可写结果。事件归属由 helper 统一处理。 */
            if (app_wifi_tryconnect_on_disconnected(disconnected)) {
                break;
            }
            app_wifi_record_loss(disconnected->reason);

            app_wifi_runtime_lock();
            s_wifi.sta_connected = false;
            s_wifi.sta_has_ip = false;
            s_wifi.sta_ip_conflict = APP_IP_CONFLICT_UNKNOWN;
            s_ip_conflict_recheck = false;
            s_ip_conflict_recheck_gen = 0;
            sta_retries_snapshot = s_wifi.sta_retries;
            app_wifi_runtime_unlock();
            s_wifi_sta_connecting = false;
            app_set_sta_ip_strings(NULL);
            app_wifi_runtime_lock();
            snprintf(s_wifi.last_disconnect, sizeof(s_wifi.last_disconnect), "%d(%s)",
                     disconnected->reason, app_wifi_reason_name(disconnected->reason));
            app_wifi_runtime_unlock();

            app_config_lock();
            net_mode_snapshot = s_config.net_mode;
            app_config_unlock();
            app_wifi_profiles_lock();
            active_profile_snapshot = s_wifi_active_profile_index;
            app_wifi_profiles_unlock();

            /* 外场可诊断:断连原因 + 重试计数必须可见。
             * 旧实现只写 last_disconnect 字符串、**不打任何日志**,现场与"设备卡死"无法区分。 */
            ESP_LOGW(TAG, "STA disconnected: reason=%d(%s) retries=%u has_sta=%d profile=%d",
                     disconnected->reason, app_wifi_reason_name(disconnected->reason),
                     (unsigned)sta_retries_snapshot,
                     (int)app_network_mode_has_sta(net_mode_snapshot),
                     active_profile_snapshot);

            /* M1 R5:迟到的断开事件在离线态只保留上面的状态卫生,
             * 之后任何重试动作(PMF 重试/直连/调度)一律禁止。 */
            if (app_wifi_connect_blocked()) {
                ESP_LOGI(TAG, "offline gate: disconnect event retry suppressed");
                break;
            }

            /* 1.3-21:210 在"AP 要求 PMF(802.11w)"时也会出现 —— 首轮 required=false 失败后,
             * 带 required=true 再试一次(每次启动只试一次,避免反复翻转)。 */
            if (disconnected->reason == 210 && !s_wifi_pmf_required_tried) {
                s_wifi_pmf_required_tried = true;
                app_wifi_runtime_lock();
                s_wifi.sta_retries = 0;
                app_wifi_runtime_unlock();
                s_wifi_sta_connecting = true;
                ESP_LOGW(TAG, "reason=210: retry once with PMF required (802.11w)");
                if (app_wifi_claim_auto("pmf_retry") != APP_WIFI_OWNER_ACT_ACCEPT) {
                    /* C3:被拒 -> 交给下一次 AUTO 以 required=true 消费 */
                    s_wifi_sta_connecting = false;
                    s_wifi_pmf_required_pending = true;
                    ESP_LOGW(TAG, "pmf_retry deferred: owner not free (pending=1)");
                    break;
                }
                if (app_wifi_retry_with_pmf_required() != ESP_OK) {
                    s_wifi_sta_connecting = false;
                    ESP_LOGW(TAG, "PMF-required retry could not start");
                }
                app_wifi_owner_release(APP_WIFI_OWNER_EV_RELEASE_AUTO, "pmf_retry");
                break;
            }

            if (app_ble_gatts_connected()) {
                /* Avoid fast_path loops while a phone is attached. With
                 * alternatives the monitor scans instead of retrying only A. */
                app_wifi_profiles_lock();
                if (active_profile_snapshot >= 0 &&
                    (unsigned)active_profile_snapshot < APP_WIFI_PROFILE_ATTEMPTED_MASK_BITS) {
                    s_wifi_attempted_mask |= (uint8_t)(1U << active_profile_snapshot);
                }
                app_wifi_profiles_unlock();
                s_wifi_sta_connecting = false;
                break;
            }

            if (app_network_mode_has_sta(net_mode_snapshot) &&
                active_profile_snapshot >= 0 &&
                sta_retries_snapshot < APP_WIFI_STA_RETRY_LIMIT) {
                app_wifi_runtime_lock();
                s_wifi.sta_retries = sta_retries_snapshot + 1U;
                app_wifi_runtime_unlock();
                s_wifi_sta_connecting = true;
                do_retry_direct = true;
            } else if (app_network_mode_has_sta(net_mode_snapshot)) {
                if (active_profile_snapshot >= 0 &&
                    (unsigned)active_profile_snapshot < APP_WIFI_PROFILE_ATTEMPTED_MASK_BITS) {
                    app_wifi_profiles_lock();
                    s_wifi_attempted_mask |= (uint8_t)(1U << active_profile_snapshot);
                    app_wifi_profiles_unlock();
                }
                need_schedule_connect = true;
            }
            if (do_retry_direct) {
                /* M1 调用点 4/5(R3.2/R5):事件链直连绕过 schedule 入口,
                 * 必须纳入原子许可 —— 门控时整支跳过,不进入 begin。
                 * WIFI-OP-RESOURCE-RACE:先非阻塞取得 AUTO,被拒即让位。 */
                if (app_wifi_claim_auto("retry_direct") != APP_WIFI_OWNER_ACT_ACCEPT) {
                    ESP_LOGD(TAG, "retry_direct deferred: owner busy");
                } else if (app_wifi_connect_begin("retry_direct")) {
                    esp_wifi_connect();
                    app_wifi_connect_end("retry_direct");
                    app_wifi_owner_release(APP_WIFI_OWNER_EV_RELEASE_AUTO, "retry_direct");
                } else {
                    app_wifi_owner_release(APP_WIFI_OWNER_EV_RELEASE_AUTO, "retry_direct");
                }
            } else if (need_schedule_connect) {
                app_wifi_schedule_connect_task(pdMS_TO_TICKS(250), "sta_disconnected_ble");
            }
            break;
        }
        default:
            break;
        }
    } else if (event_base == IP_EVENT && event_id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *event = event_data;

        /* 试连验证:拿 IP 属候选连接,不写运行时状态/不回写 profile。
         * GOT_IP 本身不带 SSID，必须用当前 AP info 校验归属；查询失败
         * 时继续等待有效事件/超时，不能误报成功或失败。 */
        if (app_wifi_tryconnect_on_got_ip(NULL)) {
            return;
        }

        /* M1 R5:离线门控下迟到的 GOT_IP 只记录,不写运行态、不启动冲突检测。 */
        if (app_wifi_connect_blocked()) {
            ESP_LOGI(TAG, "offline gate: GOT_IP ignored");
            return;
        }

        app_wifi_runtime_lock();
        s_wifi.sta_connected = true;
        s_wifi.sta_has_ip = true;
        s_wifi.sta_retries = 0;
        /* 重置 Wi-Fi 退避只依赖正式链路已获 IP，服务验证独立进行。 */
        s_wifi.link_gen++;
        s_wifi.net_verified = false;
        snprintf(s_wifi.net_verify_stage, sizeof(s_wifi.net_verify_stage), "none");
        app_wifi_runtime_unlock();
        s_wifi_sta_connecting = false;
        app_set_sta_ip_strings(&event->ip_info);
        app_wifi_stop_startup_connect_window();
        app_wifi_profiles_lock();
        s_wifi_attempted_mask = 0;
        app_wifi_profiles_unlock();
        s_wifi_rt_retry_at_ms = 0;
        s_wifi_rt_retry_step = 0;
        s_wifi_rt_retry_cycle = 0;
        app_wifi_set_startup_fallback_reason("none");
        ESP_LOGI(TAG,
                 "IP_EVENT_STA_GOT_IP: %s (t=%lldms from boot, %lldms from connected)",
                 s_wifi.sta_ip, (long long)app_wifi_now_ms(),
                 s_sta_connected_at_ms > 0 ? (long long)(app_wifi_now_ms() - s_sta_connected_at_ms) : 0LL);
        {
            uint32_t link_gen = app_wifi_link_generation();
            esp_err_t nc_err = app_netcheck_start(link_gen);

            if (nc_err != ESP_OK) {
                /* 启动失败不判通过:退避/monitor 仍在,链路按未验证保留 */
                ESP_LOGW(TAG, "netcheck start failed gen=%u err=%s",
                         link_gen, esp_err_to_name(nc_err));
            }
        }

        /* 静态 IP 模式:拿到地址后做一次 ARP 冲突探测(见 app_sta_ip_conflict_check_task) */
        {
            bool use_static = false;

            app_config_lock();
            use_static = s_config.sta_use_static;
            app_config_unlock();
            if (use_static) {
                app_sta_ip_conflict_check_start(app_wifi_link_generation());
            }
        }

        /* P0-4: 正式配置只允许由 network.apply / config.set 修改。
         * 这里原先会把自动重连选中的旧 profile（如 CMCC-502）只写
         * ssid/password 到 s_config，留下新配置的静态字段，造成 SSID
         * 与静态 IP 跨网络拼接。自动重连/profile 只是运行时回退，
         * 不得改写正式配置。 */
    }
}

/* ===== M1 启动安全:apply 拆分 / 失败记录 / LKG / 恢复链 / 离线门控 =====
 * 设计依据:docs/静态IP_M1启动安全设计稿_2026-11-03.md(冻结版)
 * 日志行为规格化的 §3.1 清单约束,发射点不得增删改格式(T15/T16 断言依据)。 */

static const char *app_wifi_apply_stage_name(app_wifi_apply_stage_t stage)
{
    switch (stage) {
    case APP_WIFI_APPLY_STAGE_WIFI_STOP:          return "wifi_stop";
    case APP_WIFI_APPLY_STAGE_SET_MODE:           return "set_mode";
    case APP_WIFI_APPLY_STAGE_SET_CONFIG:         return "set_config";
    case APP_WIFI_APPLY_STAGE_STATIC_DHCPC_STOP:  return "static_dhcpc_stop";
    case APP_WIFI_APPLY_STAGE_STATIC_PARSE:       return "static_parse";
    case APP_WIFI_APPLY_STAGE_STATIC_SET_IP:      return "static_set_ip";
    case APP_WIFI_APPLY_STAGE_STATIC_SET_DNS:     return "static_set_dns";
    case APP_WIFI_APPLY_STAGE_DHCPC_START:        return "dhcpc_start";
    case APP_WIFI_APPLY_STAGE_WIFI_START:         return "wifi_start";
    default:                                      return "none";
    }
}

const char *app_wifi_cfg_state_name_public(app_net_cfg_state_t state)
{
    switch (state) {
    case APP_NET_CFG_STATE_DHCP:                  return "dhcp";
    case APP_NET_CFG_STATE_STATIC:                return "static";
    case APP_NET_CFG_STATE_FALLBACK:              return "fallback";
    case APP_NET_CFG_STATE_OFFLINE:               return "offline_pending_config";
    case APP_NET_CFG_STATE_OFFLINE_STOP_FAILED:   return "offline_stop_failed";
    case APP_NET_CFG_STATE_OFFLINE_QUIESCE_TIMEOUT: return "offline_quiesce_timeout";
    default:                                      return "unknown";
    }
}

app_net_cfg_state_t app_wifi_get_cfg_state(void)
{
    app_net_cfg_state_t state;

    app_wifi_runtime_lock();
    state = s_wifi.cfg_state;
    app_wifi_runtime_unlock();
    return state;
}

uint32_t app_wifi_link_generation(void)
{
    uint32_t gen;

    app_wifi_runtime_lock();
    gen = s_wifi.link_gen;
    app_wifi_runtime_unlock();
    return gen;
}

uint32_t app_wifi_trial_verify_gen(void)
{
    app_wifi_tryconnect_state_lock();
    uint32_t gen = s_trial_verify_gen;
    app_wifi_tryconnect_state_unlock();
    return gen;
}

/* A broker probe cannot diagnose radio loss. Only the real STA loss path
 * initiates fallback. Legacy trials still require the original verdict. */
static void app_wifi_netcheck_on_result(uint32_t gen, bool ok, const char *stage)
{
    /* 同临界区完成比对+写入(核验 P3-2):gen 在两段锁之间换代时,
     * 旧结论不得标到新链路 */
    app_wifi_runtime_lock();
    if (s_wifi.link_gen != gen) {
        app_wifi_runtime_unlock();
        ESP_LOGD(TAG, "netcheck result gen=%u stale (cur=%u)", gen, s_wifi.link_gen);
        return;
    }
    snprintf(s_wifi.net_verify_stage, sizeof(s_wifi.net_verify_stage), "%s", stage);
    s_wifi.net_verified = ok;
    app_wifi_runtime_unlock();

    if (ok) return;
    ESP_LOGW(TAG, "broker probe failed gen=%u stage=%s, keeping LAN", gen, stage);
}

static void app_wifi_set_cfg_state(app_net_cfg_state_t state)
{
    app_wifi_runtime_lock();
    s_wifi.cfg_state = state;
    app_wifi_runtime_unlock();
    ESP_LOGI(TAG, "net_config_state=%s", app_wifi_cfg_state_name_public(state));
}

static void app_wifi_record_apply_failure(app_wifi_apply_stage_t stage, esp_err_t err,
                                          bool static_mode)
{
    app_wifi_runtime_lock();
    if (!s_wifi.apply_failure.valid) {
        /* 首个失败=根因,后续恢复失败不覆盖(设计稿 §3.1) */
        s_wifi.apply_failure.valid = true;
        s_wifi.apply_failure.stage = stage;
        s_wifi.apply_failure.err = err;
        s_wifi.apply_failure.static_mode = static_mode;
    }
    /* attempts 在 app_wifi_apply_cfg 入口计数(候选/候选重试/LKG/救援各计 1,
     * 成功也计);单周期上界 4,详见 apply_cfg 入口注释 */
    app_wifi_runtime_unlock();
    ESP_LOGE(TAG, "apply_failed stage=%s err=%s mode=%s attempt=%u",
             app_wifi_apply_stage_name(stage), esp_err_to_name(err),
             static_mode ? "static" : "dhcp",
             (unsigned)s_wifi.apply_failure.attempts);
}

static void app_wifi_build_cfg_from_config(app_wifi_apply_cfg_t *out)
{
    memset(out, 0, sizeof(*out));
    app_config_lock();
    out->sta_use_static = (s_config.sta_use_static != 0);
    app_copy_string(out->ssid, sizeof(out->ssid), s_config.sta_ssid);
    app_copy_string(out->password, sizeof(out->password), s_config.sta_password);
    app_copy_string(out->static_ip, sizeof(out->static_ip), s_config.sta_static_ip);
    app_copy_string(out->static_gw, sizeof(out->static_gw), s_config.sta_static_gateway);
    app_copy_string(out->static_mask, sizeof(out->static_mask), s_config.sta_static_netmask);
    app_copy_string(out->static_dns1, sizeof(out->static_dns1), s_config.sta_static_dns1);
    app_copy_string(out->static_dns2, sizeof(out->static_dns2), s_config.sta_static_dns2);
    app_config_unlock();
    out->valid = true;
}

/* LKG:只接受"成功应用"的快照(设计稿 §3.5 生命周期表);
 * 候选失败绝不 capture,config.set 仅保存(reboot 生效)也不经过这里。 */
static void app_wifi_lkg_capture(const app_wifi_apply_cfg_t *cfg)
{
    if (cfg == NULL || !cfg->valid) {
        return;
    }
    app_wifi_runtime_lock();
    s_wifi.lkg = *cfg;
    app_wifi_runtime_unlock();
}

static bool app_wifi_lkg_equals(const app_wifi_apply_cfg_t *cfg)
{
    bool equals;

    if (cfg == NULL) {
        return false;
    }
    app_wifi_runtime_lock();
    equals = s_wifi.lkg.valid &&
             s_wifi.lkg.sta_use_static == cfg->sta_use_static &&
             strcmp(s_wifi.lkg.ssid, cfg->ssid) == 0 &&
             strcmp(s_wifi.lkg.password, cfg->password) == 0 &&
             strcmp(s_wifi.lkg.static_ip, cfg->static_ip) == 0 &&
             strcmp(s_wifi.lkg.static_gw, cfg->static_gw) == 0 &&
             strcmp(s_wifi.lkg.static_mask, cfg->static_mask) == 0 &&
             strcmp(s_wifi.lkg.static_dns1, cfg->static_dns1) == 0 &&
             strcmp(s_wifi.lkg.static_dns2, cfg->static_dns2) == 0;
    app_wifi_runtime_unlock();
    return equals;
}

/* 原子连接许可(R3/R3.2):同一临界区内"检查离线 + inflight++"。
 * 返回 true 的调用方必须在所有路径调用 app_wifi_connect_end()。 */
static bool app_wifi_connect_blocked(void)
{
    bool blocked;

    app_wifi_runtime_lock();
    blocked = s_wifi.cfg_offline;
    app_wifi_runtime_unlock();
    return blocked;
}

/* A8:R9 入口拒绝条件 = 离线门控 || apply 危险段 hold || 等待启动事件。
 * 仅用于给出更准确的错误码;真正的互斥由 s_wifi_op_owner 保证。 */
static bool app_wifi_tryconnect_entry_blocked(void)
{
    bool blocked;

    app_wifi_runtime_lock();
    blocked = s_wifi.cfg_offline || s_wifi_apply_hold || s_wifi_apply_await_start;
    app_wifi_runtime_unlock();
    return blocked;
}

/* in-flight 上限防御:正常并发远低于此值;触顶说明配对异常,拒绝并显式报错 */
#define APP_WIFI_CONNECT_INFLIGHT_MAX 16

/* A7/A8 原语声明集中在文件头(见 s_wifi_apply_hold 定义) */

static bool app_wifi_connect_begin(const char *path)
{
    bool allowed = false;
    bool over_limit = false;
    uint32_t inflight = 0;

    app_wifi_runtime_lock();
    if (!s_wifi.cfg_offline && !s_wifi_apply_hold) {   /* A7:危险段 hold 同样拒绝新许可 */
        if (s_wifi.connect_inflight >= APP_WIFI_CONNECT_INFLIGHT_MAX) {
            over_limit = true;
            inflight = s_wifi.connect_inflight;
        } else {
            s_wifi.connect_inflight += 1;
            inflight = s_wifi.connect_inflight;
            allowed = true;
        }
    }
    app_wifi_runtime_unlock();
    if (allowed) {
        ESP_LOGD(TAG, "connect_begin inflight=%u path=%s", (unsigned)inflight, path);
#ifdef APP_WIFI_FAULT_INJECT
        app_wifi_test_connect_hold_wait(path);
#endif
    } else if (over_limit) {
        /* 配对异常信号:不得静默忽略 */
        ESP_LOGE(TAG, "connect_begin_refused inflight=%u path=%s", (unsigned)inflight, path);
    }
    return allowed;
}

static void app_wifi_connect_end(const char *path)
{
    uint32_t inflight;
    bool unpaired = false;

    app_wifi_runtime_lock();
    if (s_wifi.connect_inflight > 0) {
        s_wifi.connect_inflight -= 1;
    } else {
        /* 多 end/漏 begin 的配对异常:显式报错,不静默吞掉 */
        unpaired = true;
    }
    inflight = s_wifi.connect_inflight;
    app_wifi_runtime_unlock();
    if (unpaired) {
        ESP_LOGE(TAG, "connect_end_unpaired inflight=%u path=%s", (unsigned)inflight, path);
    } else {
        ESP_LOGD(TAG, "connect_end inflight=%u path=%s", (unsigned)inflight, path);
    }
}

/* quiesce 等待(R3.1):200ms 告警,limit_ms 为总上限;未归零返回 false,
 * 调用方禁止执行 esp_wifi_stop()。recovery=true 用 recover_ 前缀日志,
 * false 用 offline_ 前缀日志。 */
static bool app_wifi_wait_connect_inflight(int64_t limit_ms, bool recovery)
{
    int64_t start_ms = app_wifi_now_ms();
    int64_t deadline_ms = start_ms + limit_ms;
    bool warned = false;

    for (;;) {
        app_wifi_runtime_lock();
        uint32_t inflight = s_wifi.connect_inflight;
        app_wifi_runtime_unlock();

        if (inflight == 0) {
            if (recovery) {
                ESP_LOGI(TAG, "recover_quiesce_done inflight=0 elapsed=%ums",
                         (unsigned)(app_wifi_now_ms() - start_ms));
            }
            return true;
        }
        int64_t elapsed = app_wifi_now_ms() - start_ms;
        if (!warned && elapsed >= APP_WIFI_QUIESCE_WARN_MS) {
            warned = true;
            if (recovery) {
                ESP_LOGI(TAG, "recover_quiesce_wait inflight=%u elapsed=%ums",
                         (unsigned)inflight, (unsigned)elapsed);
            } else {
                ESP_LOGW(TAG, "offline_quiesce_wait: inflight=%u elapsed=%ums",
                         (unsigned)inflight, (unsigned)elapsed);
            }
        }
        if (app_wifi_now_ms() >= deadline_ms) {
            /* 日志行按冻结规格 §3.1 逐字对齐(两条格式不同,不得合并) */
            if (recovery) {
                ESP_LOGE(TAG, "recover_quiesce_timeout inflight=%u, recovery rejected",
                         (unsigned)inflight);
            } else {
                ESP_LOGE(TAG, "offline_quiesce_timeout: inflight=%u elapsed=%ums, wifi_stop NOT called",
                         (unsigned)inflight, (unsigned)elapsed);
            }
            return false;
        }
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}

static void app_wifi_apply_cfg_common_reset(void)
{
    app_wifi_runtime_lock();
    s_wifi.sta_connected = false;
    s_wifi.sta_has_ip = false;
    s_wifi.sta_ip_conflict = APP_IP_CONFLICT_UNKNOWN;
    s_ip_conflict_recheck = false;
    s_ip_conflict_recheck_gen = 0;
    s_wifi.sta_retries = 0;
    app_wifi_runtime_unlock();
    s_wifi_sta_connecting = false;
    s_wifi_pmf_required_tried = false;
    app_wifi_profiles_lock();
    s_wifi_active_profile_index = -1;
    s_wifi_attempted_mask = 0;
    app_wifi_profiles_unlock();
    app_wifi_stop_startup_connect_window();
    app_wifi_set_startup_fallback_reason("none");
    app_set_sta_ip_strings(NULL);
}

/* 核心 apply(设计稿 §3.2):成功返回 ESP_OK 并记 *stage_out=NONE;
 * 失败返回错误码并记最后执行阶段(首个失败由 record 层固化)。 */
/* A8:apply 链所有权在链入口 claim、链出口 release(含恢复链全程),
 * 与 tryconnect 通过 s_wifi_op_owner 事务级互斥。claim 失败不是配置应用
 * 失败:调用方只记录并放弃本轮,不进入恢复链。 */
static bool app_wifi_op_claim_apply(uint32_t wait_ms)
{
    int64_t deadline = app_wifi_now_ms() + (int64_t)wait_ms;

    for (;;) {
        app_wifi_owner_act_t act = app_wifi_owner_step_ev(APP_WIFI_OWNER_EV_CLAIM_APPLY,
                                                          "claim_apply");
        if (act == APP_WIFI_OWNER_ACT_ACCEPT) {
            return true;
        }
        if (act == APP_WIFI_OWNER_ACT_DENY_FAILED) {
            ESP_LOGE(TAG, "claim_apply rejected: CLEANUP_FAILED sticky");
            return false;
        }
        if (app_wifi_now_ms() >= deadline) {
            ESP_LOGW(TAG, "APPLY_BUSY_TRYX: apply abandoned after %ums", (unsigned)wait_ms);
            return false;
        }
        vTaskDelay(pdMS_TO_TICKS(50));
    }
}

static void app_wifi_op_release_apply(void)
{
    app_wifi_owner_release(APP_WIFI_OWNER_EV_RELEASE_APPLY, "release_apply");
}

static void app_wifi_apply_hold_set(void)
{
    app_wifi_runtime_lock();
    s_wifi_apply_hold = true;
    app_wifi_runtime_unlock();
}

static void app_wifi_apply_hold_clear(void)
{
    app_wifi_runtime_lock();
    bool was = s_wifi_apply_hold;
    s_wifi_apply_hold = false;
    app_wifi_runtime_unlock();
    if (was) {
        ESP_LOGD(TAG, "apply_hold_clear");
    }
}

static void app_wifi_offline_gate_clear_if_set(void)
{
    app_wifi_runtime_lock();
    bool was = s_wifi.cfg_offline;
    s_wifi.cfg_offline = false;
    app_wifi_runtime_unlock();
    if (was) {
        ESP_LOGI(TAG, "offline_gate_clear");   /* §3.1 规格行(发射点见 A7) */
    }
}

/* apply 危险段前的 in-flight 排空;1000ms 上限,超时按"本轮放弃"处理。
 * D/W 级日志,不属 §3.1 规格行。 */
static bool app_wifi_apply_drain_inflight(void)
{
    int64_t deadline = app_wifi_now_ms() + APP_WIFI_QUIESCE_LIMIT_DEFAULT_MS;

    for (;;) {
        app_wifi_runtime_lock();
        uint32_t inflight = s_wifi.connect_inflight;
        app_wifi_runtime_unlock();
        if (inflight == 0) {
            return true;
        }
        if (app_wifi_now_ms() >= deadline) {
            ESP_LOGW(TAG, "apply_drain_timeout inflight=%u", (unsigned)inflight);
            return false;
        }
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}

#ifdef APP_WIFI_FAULT_INJECT
/* ===== M1 测试构建专用故障注入(默认 OFF;与 APP_C1_TEST_HOOKS 独立) ===== */

static bool app_wifi_test_stage_from_name(const char *name, app_wifi_apply_stage_t *out)
{
    static const struct { const char *n; app_wifi_apply_stage_t s; } map[] = {
        {"wifi_stop", APP_WIFI_APPLY_STAGE_WIFI_STOP},
        {"set_mode", APP_WIFI_APPLY_STAGE_SET_MODE},
        {"set_config", APP_WIFI_APPLY_STAGE_SET_CONFIG},
        {"static_dhcpc_stop", APP_WIFI_APPLY_STAGE_STATIC_DHCPC_STOP},
        {"static_parse", APP_WIFI_APPLY_STAGE_STATIC_PARSE},
        {"static_set_ip", APP_WIFI_APPLY_STAGE_STATIC_SET_IP},
        {"static_set_dns", APP_WIFI_APPLY_STAGE_STATIC_SET_DNS},
        {"dhcpc_start", APP_WIFI_APPLY_STAGE_DHCPC_START},
        {"wifi_start", APP_WIFI_APPLY_STAGE_WIFI_START},
    };
    if (name == NULL) return false;
    for (size_t i = 0; i < sizeof(map)/sizeof(map[0]); i++) {
        if (strcmp(name, map[i].n) == 0) { *out = map[i].s; return true; }
    }
    return false;
}

static bool app_wifi_test_take_failure(app_wifi_apply_stage_t stage)
{
    bool hit = false;
    int remaining = 0;

    portENTER_CRITICAL(&s_wifi_hook_mux);
    if (s_wifi_hook.active && s_wifi_hook.fail_count > 0 &&
        s_wifi_hook.fail_stage == stage) {
        s_wifi_hook.fail_count -= 1;
        remaining = s_wifi_hook.fail_count;
        hit = true;
    }
    portEXIT_CRITICAL(&s_wifi_hook_mux);
    if (hit) {
        ESP_LOGW(TAG, "hook_apply_fail stage=%s remaining=%d",
                 app_wifi_apply_stage_name(stage), remaining);
    }
    return hit;
}

static bool app_wifi_test_take_stop_failure(void)
{
    bool hit = false;
    int remaining = 0;

    portENTER_CRITICAL(&s_wifi_hook_mux);
    if (s_wifi_hook.active && s_wifi_hook.stop_fail_count > 0) {
        s_wifi_hook.stop_fail_count -= 1;
        remaining = s_wifi_hook.stop_fail_count;
        hit = true;
    }
    portEXIT_CRITICAL(&s_wifi_hook_mux);
    if (hit) {
        ESP_LOGW(TAG, "hook_stop_fail remaining=%d", remaining);
    }
    return hit;
}

/* connect_begin 成功后、驱动调用前的挂起(T15/T16):默认 2000ms 自释放,
 * 防止测试脚本异常把 inflight 永久占住。 */
static void app_wifi_test_connect_hold_wait(const char *path)
{
    bool claimed = false;
    bool released = false;
    int timeout_ms = 0;
    uint32_t seq = 0;
    uint32_t my_gen = 0;
    int64_t deadline;

    /* 单次领取:只有第一个 connect 调用拿到本轮 hold;保存本轮 generation,
     * 退出时只有 generation 未变才允许清理状态,避免覆盖新一轮布防。 */
    portENTER_CRITICAL(&s_wifi_hook_mux);
    if (s_wifi_hook.active && s_wifi_hook.hold_armed && !s_wifi_hook.hold_claimed) {
        s_wifi_hook.hold_claimed = true;
        s_wifi_hook.hold_seq += 1;
        seq = s_wifi_hook.hold_seq;
        my_gen = s_wifi_hook.hold_gen;
        timeout_ms = s_wifi_hook.hold_timeout_ms;
        claimed = true;
    }
    portEXIT_CRITICAL(&s_wifi_hook_mux);
    if (!claimed) {
        return;
    }
    ESP_LOGW(TAG, "hook_connect_hold_begin path=%s seq=%u gen=%u timeout=%dms",
             path, (unsigned)seq, (unsigned)my_gen, timeout_ms);
    deadline = app_wifi_now_ms() + timeout_ms;
    for (;;) {
        bool superseded;
        portENTER_CRITICAL(&s_wifi_hook_mux);
        released = s_wifi_hook.hold_release;
        superseded = (s_wifi_hook.hold_gen != my_gen);
        portEXIT_CRITICAL(&s_wifi_hook_mux);
        if (superseded) {
            ESP_LOGW(TAG, "hook_connect_hold_superseded gen=%u", (unsigned)my_gen);
            break;
        }
        if (released || app_wifi_now_ms() >= deadline) {
            break;
        }
        vTaskDelay(pdMS_TO_TICKS(10));   /* 等待期间不持锁 */
    }
    portENTER_CRITICAL(&s_wifi_hook_mux);
    if (s_wifi_hook.hold_gen == my_gen) {   /* 只有本轮仍有效才清理 */
        s_wifi_hook.hold_claimed = false;
        s_wifi_hook.hold_armed = false;
        s_wifi_hook.hold_release = false;
    }
    portEXIT_CRITICAL(&s_wifi_hook_mux);
    if (released) {
        ESP_LOGW(TAG, "hook_connect_hold_end path=%s seq=%u (released)",
                 path, (unsigned)seq);
    } else {
        ESP_LOGE(TAG, "hook_connect_hold_timeout path=%s seq=%u",
                 path, (unsigned)seq);
    }
}

esp_err_t app_wifi_test_hook(const char *action, const char *stage,
                             int count, int timeout_ms)
{
    if (action == NULL) {
        return ESP_ERR_INVALID_ARG;
    }
    if (strcmp(action, "apply_fail") == 0) {
        app_wifi_apply_stage_t st;
        if (!app_wifi_test_stage_from_name(stage, &st) || count <= 0) {
            return ESP_ERR_INVALID_ARG;
        }
        portENTER_CRITICAL(&s_wifi_hook_mux);
        s_wifi_hook.active = true;
        s_wifi_hook.fail_stage = st;
        s_wifi_hook.fail_count = count;
        portEXIT_CRITICAL(&s_wifi_hook_mux);
        ESP_LOGW(TAG, "hook_armed apply_fail stage=%s count=%d", stage, count);
        return ESP_OK;
    }
    if (strcmp(action, "stop_fail") == 0) {
        if (count <= 0) return ESP_ERR_INVALID_ARG;
        portENTER_CRITICAL(&s_wifi_hook_mux);
        s_wifi_hook.active = true;
        s_wifi_hook.stop_fail_count = count;
        portEXIT_CRITICAL(&s_wifi_hook_mux);
        ESP_LOGW(TAG, "hook_armed stop_fail count=%d", count);
        return ESP_OK;
    }
    if (strcmp(action, "cleanup_hold") == 0) {
        if (timeout_ms <= 0 || timeout_ms > 40000) {
            return ESP_ERR_INVALID_ARG;   /* 上限 40s：足够覆盖 25s abort，且不会无限阻塞 */
        }
        portENTER_CRITICAL(&s_wifi_hook_mux);
        s_wifi_hook.cleanup_hold_ms = timeout_ms;
        portEXIT_CRITICAL(&s_wifi_hook_mux);
        ESP_LOGW(TAG, "hook_armed cleanup_hold %dms (R6)", timeout_ms);
        return ESP_OK;
    }
    if (strcmp(action, "restart_wake_fail") == 0) {
        int n = (count > 0) ? count : 1;
        portENTER_CRITICAL(&s_wifi_hook_mux);
        s_wifi_hook.restart_wake_fail += n;
        portEXIT_CRITICAL(&s_wifi_hook_mux);
        ESP_LOGW(TAG, "hook_armed restart_wake_fail count=%d", n);
        return ESP_OK;
    }
    if (strcmp(action, "connect_hold") == 0) {
        esp_err_t ret = ESP_OK;
        if (timeout_ms > 10000) {
            return ESP_ERR_INVALID_ARG;   /* 上限 10s,防止误操作长期占用许可 */
        }
        portENTER_CRITICAL(&s_wifi_hook_mux);
        if (s_wifi_hook.hold_claimed) {
            ret = ESP_ERR_INVALID_STATE;  /* 上一轮 hold 尚未结束:拒绝覆盖 */
        } else {
            s_wifi_hook.active = true;
            s_wifi_hook.hold_armed = true;
            s_wifi_hook.hold_claimed = false;
            s_wifi_hook.hold_release = false;
            s_wifi_hook.hold_gen += 1;
            s_wifi_hook.hold_timeout_ms = (timeout_ms > 0) ? timeout_ms : 2000;
        }
        portEXIT_CRITICAL(&s_wifi_hook_mux);
        if (ret != ESP_OK) {
            ESP_LOGW(TAG, "hook_connect_hold_busy");
            return ret;
        }
        ESP_LOGW(TAG, "hook_armed connect_hold timeout=%dms",
                 (timeout_ms > 0) ? timeout_ms : 2000);
        return ESP_OK;
    }
    if (strcmp(action, "connect_release") == 0) {
        portENTER_CRITICAL(&s_wifi_hook_mux);
        s_wifi_hook.hold_release = true;
        portEXIT_CRITICAL(&s_wifi_hook_mux);
        ESP_LOGW(TAG, "hook_connect_release");
        return ESP_OK;
    }
    if (strcmp(action, "force_offline") == 0) {
        ESP_LOGW(TAG, "hook_force_offline");
        app_wifi_enter_offline();
        return ESP_OK;
    }
    if (strcmp(action, "status") == 0) {
        bool active;
        app_wifi_apply_stage_t st;
        int fail_count;
        int stop_count;
        bool hold_armed;
        bool await;
        uint32_t consumed;
        uint32_t completed;
        int rw_fail;
        int hold_ms;

        portENTER_CRITICAL(&s_wifi_hook_mux);
        active = s_wifi_hook.active;
        st = s_wifi_hook.fail_stage;
        fail_count = s_wifi_hook.fail_count;
        stop_count = s_wifi_hook.stop_fail_count;
        hold_armed = s_wifi_hook.hold_armed;
        rw_fail = s_wifi_hook.restart_wake_fail;
        hold_ms = s_wifi_hook.cleanup_hold_ms;
        portEXIT_CRITICAL(&s_wifi_hook_mux);
        app_wifi_runtime_lock();
        await = s_wifi_apply_await_start;
        consumed = s_wifi_apply_start_consumed_gen;
        completed = s_wifi_apply_start_completed_gen;
        app_wifi_runtime_unlock();
        ESP_LOGI(TAG, "hook_status active=%d fail_stage=%s fail_count=%d stop_fail=%d "
                      "hold_armed=%d restart_wake_fail=%d cleanup_hold_ms=%d await=%d consumed=%u completed=%u",
                 (int)active, app_wifi_apply_stage_name(st), fail_count, stop_count,
                 (int)hold_armed, rw_fail, hold_ms, (int)await, (unsigned)consumed,
                 (unsigned)completed);
        return ESP_OK;
    }
    if (strcmp(action, "clear") == 0) {
        portENTER_CRITICAL(&s_wifi_hook_mux);
        /* 先推进 generation 使旧等待者退出时不清理新状态;
         * 置 release 唤醒等待者;claimed 归零允许后续重新布防。 */
        s_wifi_hook.hold_gen += 1;
        s_wifi_hook.hold_release = true;
        s_wifi_hook.hold_armed = false;
        s_wifi_hook.hold_claimed = false;
        s_wifi_hook.active = false;
        s_wifi_hook.fail_count = 0;
        s_wifi_hook.stop_fail_count = 0;
        s_wifi_hook.restart_wake_fail = 0;   /* S6：R4 注入撤销，避免残留影响后续唤醒 */
        s_wifi_hook.cleanup_hold_ms = 0;     /* S6：R6 注入撤销，避免后续 cleanup 被阻塞 */
        s_wifi_hook.hold_timeout_ms = 0;
        portEXIT_CRITICAL(&s_wifi_hook_mux);
        ESP_LOGW(TAG, "hook_cleared");
        return ESP_OK;
    }
    return ESP_ERR_INVALID_ARG;
}
#endif /* APP_WIFI_FAULT_INJECT */

/* P1:无副作用探测"STA 驱动已 start"。
 * 契约(esp_wifi.h):esp_wifi_sta_get_ap_info 返回 ESP_OK=已连接、
 * ESP_ERR_WIFI_NOT_CONNECT=已启动但未连接;未初始化/未启动走其它错误码。
 * 所以 NOT_CONNECT 等价于"STA_START 语义已完成,只差连接"。
 * 探测未命中(返回 false)不改变任何状态,行为退回纯等事件。 */
static bool app_wifi_sta_driver_started_probe(void)
{
    wifi_ap_record_t ap = {0};
    esp_err_t err = esp_wifi_sta_get_ap_info(&ap);

    return err == ESP_OK || err == ESP_ERR_WIFI_NOT_CONNECT;
}

static esp_err_t app_wifi_apply_cfg(const app_wifi_apply_cfg_t *cfg,
                                    app_wifi_apply_stage_t *stage_out)
{
    wifi_config_t sta_cfg = {0};
    esp_err_t err;
    app_wifi_apply_stage_t stage = APP_WIFI_APPLY_STAGE_NONE;

    /* A8:所有权由链入口 claim(调用方),这里只在本 apply 内封锁新许可并
     * 排空已获许可的自动连接调用;tryconnect 互斥由 OP_APPLY 保证。 */
    app_wifi_apply_hold_set();
    if (!app_wifi_apply_drain_inflight()) {
        app_wifi_apply_hold_clear();
        if (stage_out != NULL) {
            *stage_out = APP_WIFI_APPLY_STAGE_NONE;
        }
        return ESP_ERR_INVALID_STATE;
    }

    if (cfg == NULL || !cfg->valid || s_sta_netif == NULL) {
        app_wifi_apply_hold_clear();
        if (stage_out != NULL) {
            *stage_out = APP_WIFI_APPLY_STAGE_SET_MODE;
        }
        return ESP_ERR_INVALID_STATE;
    }

    /* attempts 计数(§3.1/A5):参数有效、真正进入应用流程才计 1;
     * 候选/候选重试/LKG/DHCP 救援均计,成功也计 —— boot 正常=1。
     * 引入 retry_candidate 后单周期上界为 4(候选 + 重试 + 救援):
     * attempts 只是计数、无硬门控;恢复链只走一次且不递归,不存在循环。 */
    app_wifi_runtime_lock();
    s_wifi.apply_failure.attempts += 1;
    app_wifi_runtime_unlock();

    app_copy_fixed_bytes(sta_cfg.sta.ssid, sizeof(sta_cfg.sta.ssid), cfg->ssid);
    app_copy_fixed_bytes(sta_cfg.sta.password, sizeof(sta_cfg.sta.password), cfg->password);
    sta_cfg.sta.threshold.authmode =
        (strlen((const char *)sta_cfg.sta.password) >= 8) ? APP_WIFI_STA_AUTHMODE_MIN : WIFI_AUTH_OPEN;
    sta_cfg.sta.pmf_cfg.capable = true;
    sta_cfg.sta.pmf_cfg.required = false;
    sta_cfg.sta.scan_method = WIFI_FAST_SCAN;
    app_wifi_log_sta_cfg("apply_cfg", &sta_cfg);
    ESP_LOGI(TAG, "apply_cfg: STA-only sta_pwd_len=%u static=%d",
             (unsigned)strlen((const char *)sta_cfg.sta.password),
             (int)cfg->sta_use_static);

    stage = APP_WIFI_APPLY_STAGE_WIFI_STOP;
#ifdef APP_WIFI_FAULT_INJECT
    if (app_wifi_test_take_failure(APP_WIFI_APPLY_STAGE_WIFI_STOP)) {
        err = ESP_FAIL;
        goto out_fail;
    }
#endif
    err = esp_wifi_stop();
    if (err != ESP_OK && err != ESP_ERR_WIFI_NOT_STARTED && err != ESP_ERR_WIFI_NOT_INIT) {
        ESP_LOGE(TAG, "apply_cfg: wifi_stop failed: %s", esp_err_to_name(err));
        goto out_fail;
    }

    /* esp_wifi_stop may omit STA_DISCONNECTED. */
    app_wifi_runtime_lock();
    bool old_link = s_wifi.sta_connected || s_wifi.sta_has_ip;
    app_wifi_runtime_unlock();
    if (old_link) app_wifi_record_loss(0);
    app_wifi_apply_cfg_common_reset();

    stage = APP_WIFI_APPLY_STAGE_SET_MODE;
#ifdef APP_WIFI_FAULT_INJECT
    if (app_wifi_test_take_failure(APP_WIFI_APPLY_STAGE_SET_MODE)) {
        err = ESP_FAIL;
        goto out_fail;
    }
#endif
    err = esp_wifi_set_mode(WIFI_MODE_STA);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "apply_cfg: set_mode STA failed: %s", esp_err_to_name(err));
        goto out_fail;
    }

    stage = APP_WIFI_APPLY_STAGE_SET_CONFIG;
#ifdef APP_WIFI_FAULT_INJECT
    if (app_wifi_test_take_failure(APP_WIFI_APPLY_STAGE_SET_CONFIG)) {
        err = ESP_FAIL;
        goto out_fail;
    }
#endif
    err = esp_wifi_set_config(WIFI_IF_STA, &sta_cfg);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "apply_cfg: set sta config failed: %s", esp_err_to_name(err));
        goto out_fail;
    }

    if (cfg->sta_use_static) {
        err = app_configure_sta_static_ip(cfg, &stage);
        if (err != ESP_OK) {
            ESP_LOGE(TAG, "apply_cfg: static ip config failed: %s", esp_err_to_name(err));
            goto out_fail;
        }
    } else {
        /* M2-02 修正(2026-12-13):IDF 的 esp_netif_set_dns_info() 拒绝 ANY
         * (0.0.0.0),无法在 DHCP 启动前清除静态 DNS;此步已移除。
         * static→DHCP 的残留 DNS 记为已知限制,DHCP option 6 会覆盖可用值。 */
        /* A4(§10.7):DHCP client 启动硬错误属 apply 失败(阶段 dhcpc_start),
         * 不得带病返回成功 —— 救援语义要求 DHCP 真正启动。ALREADY_STARTED
         * 视为成功;netif 未 UP 时 IDF 返回 OK 并置 INIT(连接后启动)。 */
        stage = APP_WIFI_APPLY_STAGE_DHCPC_START;
#ifdef APP_WIFI_FAULT_INJECT
    if (app_wifi_test_take_failure(APP_WIFI_APPLY_STAGE_DHCPC_START)) {
        err = ESP_FAIL;
        goto out_fail;
    }
#endif
        err = esp_netif_dhcpc_start(s_sta_netif);
        if (err != ESP_OK && err != ESP_ERR_ESP_NETIF_DHCP_ALREADY_STARTED) {
            ESP_LOGE(TAG, "apply_cfg: dhcpc_start failed: %s", esp_err_to_name(err));
            goto out_fail;
        }
    }

    /* A8:置 await 后启动;门控/hold 的释放在 STA_START 处理器内完成
     * (driver 已 start 且窗口逻辑同点执行),此处不做任何提前释放。 */
    stage = APP_WIFI_APPLY_STAGE_WIFI_START;
#ifdef APP_WIFI_FAULT_INJECT
    if (app_wifi_test_take_failure(APP_WIFI_APPLY_STAGE_WIFI_START)) {
        err = ESP_FAIL;
        goto out_fail;
    }
#endif
    app_wifi_runtime_lock();
    s_wifi_apply_await_start = true;
    s_wifi_apply_start_consumed_gen = 0;
    s_wifi_apply_start_completed_gen = 0;
    s_wifi_apply_start_gen += 1;
    uint32_t start_gen = s_wifi_apply_start_gen;
    app_wifi_runtime_unlock();
    if (s_wifi_start_events != NULL) {
        xEventGroupClearBits(s_wifi_start_events, APP_WIFI_START_EVENT_BIT);
    }
    ESP_LOGI(TAG, "apply_await_start gen=%u", (unsigned)start_gen);

    err = esp_wifi_start();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "apply_cfg: start failed: %s", esp_err_to_name(err));
        app_wifi_runtime_lock();
        s_wifi_apply_await_start = false;
        app_wifi_runtime_unlock();
        goto out_fail;
    }

    /* 等待本次 START:事件处理器释放门控/hold、开启动窗口并置位。
     * P1:等待期间周期性探测驱动状态(不再只等事件);探测命中走与
     * STA_START 处理器相同的完成序列。超时不得强放门控(A8 裁决)。 */
    {
        /* 以 completed_gen 为唯一完成判据(event bit 只是唤醒手段):
         * 事件已消费但窗口/调度未完成时,继续有界等待,不提前返回。 */
        int64_t started_at = app_wifi_now_ms();
        int64_t deadline = started_at + APP_WIFI_START_PROBE_TOTAL_MS;
        int64_t next_probe_at = started_at + APP_WIFI_START_PROBE_INTERVAL_MS;
        bool completed = false;

        while (app_wifi_now_ms() < deadline) {
            if (s_wifi_start_events != NULL) {
                xEventGroupWaitBits(s_wifi_start_events, APP_WIFI_START_EVENT_BIT,
                                    pdTRUE, pdFALSE, pdMS_TO_TICKS(50));
            } else {
                vTaskDelay(pdMS_TO_TICKS(20));
            }
            app_wifi_runtime_lock();
            completed = (s_wifi_apply_start_completed_gen == start_gen);
            app_wifi_runtime_unlock();
            if (completed) {
                break;
            }

            int64_t now_ms = app_wifi_now_ms();
            if (now_ms < next_probe_at) {
                continue;
            }
            next_probe_at = now_ms + APP_WIFI_START_PROBE_INTERVAL_MS;
            if (!app_wifi_sta_driver_started_probe()) {
                continue;
            }

            /* 驱动已 start:先在同一临界区消费 await,再按 A8 顺序
             * (窗口 → 门控 → hold → 调度 → 完成标记)收尾。 */
            bool claimed = false;
            app_wifi_runtime_lock();
            if (s_wifi_apply_await_start && s_wifi_apply_start_gen == start_gen) {
                s_wifi_apply_await_start = false;
                s_wifi_apply_start_consumed_gen = start_gen;
                claimed = true;
            }
            app_wifi_runtime_unlock();
            if (!claimed) {
                continue;   /* 事件处理器已抢先消费/完成 */
            }
            ESP_LOGW(TAG, "apply_start_probe gen=%u t=%lldms driver_started=1",
                     (unsigned)start_gen, (long long)(now_ms - started_at));
            app_wifi_start_startup_connect_window();
            app_wifi_offline_gate_clear_if_set();
            app_wifi_apply_hold_clear();
            if (!app_wifi_schedule_connect_task(0, "apply_start_probe")) {
                ESP_LOGW(TAG, "probe first schedule deferred to monitor (gen=%u)",
                         (unsigned)start_gen);
            }
            app_wifi_runtime_lock();
            s_wifi_apply_start_completed_gen = start_gen;
            s_wifi_probe_completed_gen = start_gen;
            app_wifi_runtime_unlock();
            if (s_wifi_start_events != NULL) {
                xEventGroupSetBits(s_wifi_start_events, APP_WIFI_START_EVENT_BIT);
            }
            completed = true;
            break;
        }
        if (!completed) {
            bool consumed;
            app_wifi_runtime_lock();
            consumed = (s_wifi_apply_start_consumed_gen == start_gen);
            if (!consumed) {
                s_wifi_apply_await_start = false;
            }
            app_wifi_runtime_unlock();
            if (consumed) {
                /* 已消费未完成:再给窗口/调度一个有界窗口 */
                int64_t grace = app_wifi_now_ms() + 500;
                while (app_wifi_now_ms() < grace) {
                    vTaskDelay(pdMS_TO_TICKS(20));
                    app_wifi_runtime_lock();
                    completed = (s_wifi_apply_start_completed_gen == start_gen);
                    app_wifi_runtime_unlock();
                    if (completed) { break; }
                }
            }
            if (!completed) {
                ESP_LOGE(TAG, "apply_start_timeout gen=%u, gate stays closed",
                         (unsigned)start_gen);
                /* 代际串扰修复(静态 re-apply 观察项,2026-11-05):清除 await,
                 * 让迟到的本代 STA_START 走非 await 分支(离线门控下 ignored),
                 * 防止迟到事件在 out_fail 关门后再次执行 gate_clear + 开窗口。 */
                app_wifi_runtime_lock();
                s_wifi_apply_await_start = false;
                app_wifi_runtime_unlock();
                err = ESP_ERR_TIMEOUT;
                stage = APP_WIFI_APPLY_STAGE_WIFI_START;
                goto out_fail;
            }
            ESP_LOGW(TAG, "apply_start_completed_late gen=%u, treat as started",
                     (unsigned)start_gen);
        }
    }

    /* A5:LKG 统一更新点 —— 只有 apply 成功出口负责 capture,
     * 调用方不再自行 capture;失败候选不可能覆盖上次成功配置。 */
    app_wifi_lkg_capture(cfg);
    if (stage_out != NULL) {
        *stage_out = APP_WIFI_APPLY_STAGE_NONE;
    }
    ESP_LOGI(TAG, "apply_cfg: started (gen=%u)", (unsigned)start_gen);
    return ESP_OK;

out_fail:
    /* A8:本 apply 已停过 driver 却未成功 start —— 必须进入离线门控,
     * 不允许失败候选留下开放连接窗口(在线 restart 同样适用)。
     * 顺序要求:同一临界区内先关门、再清 hold,不暴露 (gate=0,hold=0) 中间态。 */
    app_wifi_runtime_lock();
    bool was_offline = s_wifi.cfg_offline;
    bool hold_was = s_wifi_apply_hold;
    s_wifi.cfg_offline = true;
    s_wifi_apply_hold = false;
    app_wifi_runtime_unlock();
    if (hold_was) {
        ESP_LOGD(TAG, "apply_hold_clear");
    }
    if (!was_offline) {
        ESP_LOGW(TAG, "gate_set by apply failure stage=%s", app_wifi_apply_stage_name(stage));
    }
    if (stage_out != NULL) {
        *stage_out = stage;
    }
    return err;
}

/* 离线进入(设计稿 §3.6 固定顺序):先门控,后 quiesce,最后才允许 stop;
 * in-flight 未归零绝不 stop(R3.1)。stop 成功时统一复位连接中标志
 * (§10.2-6:esp_wifi_stop() 不保证产生 STA_DISCONNECTED)。 */
static void app_wifi_enter_offline(void)
{
    esp_err_t stop_err;

    app_wifi_runtime_lock();
    s_wifi.cfg_offline = true;
    app_wifi_runtime_unlock();
    ESP_LOGI(TAG, "offline_gate_set");

    app_wifi_stop_startup_connect_window();

    if (!app_wifi_wait_connect_inflight(APP_WIFI_QUIESCE_LIMIT_DEFAULT_MS, false)) {
        app_wifi_set_cfg_state(APP_NET_CFG_STATE_OFFLINE_QUIESCE_TIMEOUT);
        /* 门控保持;不 stop、不重试、不重启;BLE 救援可用 */
        return;
    }

    ESP_LOGI(TAG, "wifi_stop_begin");
#ifdef APP_WIFI_FAULT_INJECT
    if (app_wifi_test_take_stop_failure()) {
        stop_err = ESP_FAIL;
    } else
#endif
    {
        stop_err = esp_wifi_stop();
    }
    ESP_LOGI(TAG, "wifi_stop_end err=%s",
             stop_err == ESP_OK ? "none" : esp_err_to_name(stop_err));
    if (stop_err == ESP_OK || stop_err == ESP_ERR_WIFI_NOT_STARTED ||
        stop_err == ESP_ERR_WIFI_NOT_INIT) {
        /* §10.2-6 定稿:离线进入时统一复位连接中状态,避免残留 true
         * 抑制恢复链 apply 后的新连接调度。 */
        /* 注意:connect_inflight 不在此复位 —— 它是同步原语状态,只能由
         * begin/end 改写(§10.7-A6);quiesce 已证明其为 0,保持原值。 */
        app_wifi_runtime_lock();
        s_wifi.sta_connected = false;
        s_wifi.sta_has_ip = false;
        s_wifi.sta_ip_conflict = APP_IP_CONFLICT_UNKNOWN;
        s_ip_conflict_recheck = false;
        s_ip_conflict_recheck_gen = 0;
        s_wifi.sta_retries = 0;
        app_wifi_runtime_unlock();
        s_wifi_sta_connecting = false;
        s_wifi_connecting_since_ms = 0;
        app_wifi_set_connected_ssid("");
        app_set_sta_ip_strings(NULL);
        app_wifi_runtime_lock();
        s_wifi.apply_failure.offline_stop_err = ESP_OK;
        app_wifi_runtime_unlock();
        app_wifi_set_cfg_state(APP_NET_CFG_STATE_OFFLINE);
        ESP_LOGE(TAG, "offline_pending_config: wifi stopped, BLE rescue only");
    } else {
        app_wifi_runtime_lock();
        s_wifi.apply_failure.offline_stop_err = stop_err;
        app_wifi_runtime_unlock();
        app_wifi_set_cfg_state(APP_NET_CFG_STATE_OFFLINE_STOP_FAILED);
        ESP_LOGE(TAG, "offline_stop_failed err=%s, gate remains, BLE rescue only",
                 esp_err_to_name(stop_err));
    }
}

/* 恢复链(设计稿 §3.3):LKG(仅运行期且与失败候选不同)→ DHCP 救援 → 离线;
 * 每个启动周期最多一次,禁止重启兜底,禁止重复同一失败配置。 */
static void app_wifi_recover_from_apply_failure(const app_wifi_apply_cfg_t *failed)
{
    app_wifi_apply_cfg_t rescue;
    app_wifi_apply_stage_t stage = APP_WIFI_APPLY_STAGE_NONE;
    esp_err_t err;

    /* ⓪ 候选重试(静态 re-apply 观察项,2026-11-05):候选==LKG==持久配置时,
     * 失败多半是 STA_START 事件迟到/丢失而非配置本身 —— 重试候选一次,
     * 避免"静态被自己的 DHCP 救援永久降级"。重试计入 attempts(恢复链 ≤3)。
     * 仅此一次,不再递归;仍失败继续走原恢复链。 */
    if (app_wifi_lkg_equals(failed)) {
        app_wifi_apply_stage_t retry_stage = APP_WIFI_APPLY_STAGE_NONE;
        esp_err_t retry_err;

        ESP_LOGW(TAG, "recover action=retry_candidate begin (candidate==lkg==persistent)");
        retry_err = app_wifi_apply_cfg(failed, &retry_stage);
        if (retry_err == ESP_OK) {
            app_wifi_runtime_lock();
            app_copy_string(s_wifi.apply_failure.recovery,
                            sizeof(s_wifi.apply_failure.recovery), "retry_candidate");
            app_wifi_runtime_unlock();
            app_wifi_set_cfg_state(failed->sta_use_static ? APP_NET_CFG_STATE_STATIC
                                                          : APP_NET_CFG_STATE_DHCP);
            ESP_LOGW(TAG, "recover action=retry_candidate result=ok");
            return;
        }
        if (retry_stage == APP_WIFI_APPLY_STAGE_NONE) {
            ESP_LOGW(TAG, "recover action=retry_candidate abandoned (busy/drain)");
        } else {
            app_wifi_record_apply_failure(retry_stage, retry_err, failed->sta_use_static);
            ESP_LOGW(TAG, "recover action=retry_candidate result=fail err=%s",
                     esp_err_to_name(retry_err));
        }
    }

    /* ① LKG 恢复:仅当 LKG 有效且与失败候选不同(§1.3 硬约束) */
    if (!app_wifi_lkg_equals(failed)) {
        app_wifi_runtime_lock();
        app_wifi_apply_cfg_t lkg_copy = s_wifi.lkg;
        app_wifi_runtime_unlock();
        if (lkg_copy.valid) {
            ESP_LOGW(TAG, "recover action=lkg_restore begin");
            err = app_wifi_apply_cfg(&lkg_copy, &stage);
            if (err == ESP_OK) {
                app_wifi_runtime_lock();
                app_copy_string(s_wifi.apply_failure.recovery,
                                sizeof(s_wifi.apply_failure.recovery), "lkg_restore");
                app_wifi_runtime_unlock();
                app_wifi_set_cfg_state(lkg_copy.sta_use_static ? APP_NET_CFG_STATE_STATIC
                                                               : APP_NET_CFG_STATE_DHCP);
                ESP_LOGW(TAG, "recover action=lkg_restore result=ok");
                return;
            }
            if (stage == APP_WIFI_APPLY_STAGE_NONE) {
                ESP_LOGW(TAG, "recover action=lkg_restore abandoned (busy/drain)");
            } else {
                app_wifi_record_apply_failure(stage, err, lkg_copy.sta_use_static);
                ESP_LOGW(TAG, "recover action=lkg_restore result=fail err=%s",
                         esp_err_to_name(err));
            }
        }
    }

    /* ② DHCP 救援:沿用 SSID/口令,仅 IP 模式降级;不改 s_config/NVS */
    rescue = *failed;
    rescue.sta_use_static = false;
    ESP_LOGW(TAG, "recover action=dhcp_rescue begin");
    err = app_wifi_apply_cfg(&rescue, &stage);
    if (err == ESP_OK) {
        /* LKG 已由 apply_cfg 成功出口统一 capture(A5) */
        app_wifi_runtime_lock();
        app_copy_string(s_wifi.apply_failure.recovery,
                        sizeof(s_wifi.apply_failure.recovery), "dhcp_rescue");
        app_wifi_runtime_unlock();
        app_wifi_set_cfg_state(APP_NET_CFG_STATE_FALLBACK);
        ESP_LOGW(TAG, "recover action=dhcp_rescue result=ok state=fallback");
        return;
    }
    if (stage == APP_WIFI_APPLY_STAGE_NONE) {
        ESP_LOGW(TAG, "recover action=dhcp_rescue abandoned (busy/drain)");
    } else {
        app_wifi_record_apply_failure(stage, err, rescue.sta_use_static);
        ESP_LOGW(TAG, "recover action=dhcp_rescue result=fail err=%s", esp_err_to_name(err));
    }

    /* ③ 离线待配置(先门控,后 stop;quiesce 超限则不 stop) */
    app_wifi_enter_offline();
}

/* 受控恢复的 quiesce 前置(R6):恢复不是绕过 quiesce 的通道。
 * 离线态下先重新等待 in-flight 归零;仍超限则拒绝本次恢复,门控保持。 */
static bool app_wifi_recover_quiesce(void)
{
    app_wifi_runtime_lock();
    bool offline = s_wifi.cfg_offline;
    app_wifi_runtime_unlock();
    if (!offline) {
        /* 非离线 restart:apply_cfg 内部的 hold+drain 提供与连接的互斥(A7) */
        return true;
    }
    /* A7 修正:只确认 quiesce,绝不清门控 —— 门控由胜出 apply 的危险段
     * 结束处(esp_wifi_start 前)统一释放;超时则拒绝本轮恢复,门控保持。 */
    return app_wifi_wait_connect_inflight(APP_WIFI_QUIESCE_LIMIT_DEFAULT_MS, true);
}

/* 启动路径(设计稿 §3.2):失败不再 abort,按恢复动作处理;
 * 平台级初始化的 ESP_ERROR_CHECK 保留在 app_start_wifi,不在本函数。 */
static void app_wifi_boot_apply_or_recover(void)
{
    app_wifi_apply_cfg_t cfg;
    app_wifi_apply_stage_t stage = APP_WIFI_APPLY_STAGE_NONE;
    esp_err_t err;

    /* A8:链入口取得 OP_APPLY;启动期无 tryconnect 竞争者,不等待 */
    if (!app_wifi_op_claim_apply(0)) {
        ESP_LOGW(TAG, "boot apply abandoned (op busy)");
        return;
    }
    app_wifi_build_cfg_from_config(&cfg);
    ESP_LOGI(TAG, "apply_begin mode=%s source=boot",
             cfg.sta_use_static ? "static" : "dhcp");
    err = app_wifi_apply_cfg(&cfg, &stage);
    if (err == ESP_OK) {
        /* LKG 已由 apply_cfg 成功出口统一 capture(A5) */
        app_wifi_set_cfg_state(cfg.sta_use_static ? APP_NET_CFG_STATE_STATIC
                                                  : APP_NET_CFG_STATE_DHCP);
        app_wifi_op_release_apply();
        return;
    }
    if (stage == APP_WIFI_APPLY_STAGE_NONE) {
        /* A5/A8:drain 放弃 —— 启动期无并发链,理论不可达;保持 BLE 可用 */
        ESP_LOGW(TAG, "boot apply abandoned (drain)");
        app_wifi_op_release_apply();
        return;
    }
    app_wifi_record_apply_failure(stage, err, cfg.sta_use_static);
    app_wifi_recover_from_apply_failure(&cfg);
    app_wifi_op_release_apply();
}

static esp_err_t app_wifi_perform_scan_impl(void)
{
    uint16_t number = WIFI_SCAN_LIST_SIZE;
    wifi_scan_config_t scan_cfg = {0};
    esp_err_t err;

    /* M2(评审):护栏——扫描必须在 TRYX/AUTO 所有权内。
     * 当前三个调用点(预扫描/auto profile 扫描/命令扫描)都持权;
     * 这条留给未来新增调用者,只告警不改行为,避免误伤既有路径。 */
    {
        app_wifi_owner_t scan_owner;

        app_wifi_tryconnect_state_lock();
        scan_owner = s_wifi_owner.owner;
        app_wifi_tryconnect_state_unlock();
        if (scan_owner != APP_WIFI_OWNER_TRYX && scan_owner != APP_WIFI_OWNER_AUTO) {
            ESP_LOGE(TAG, "scan without owner: owner=%s (guardrail)",
                     app_wifi_owner_name(scan_owner));
        }
    }

    scan_cfg.ssid = NULL;
    scan_cfg.bssid = NULL;
    scan_cfg.channel = 0;
    scan_cfg.show_hidden = false;
    scan_cfg.scan_type = WIFI_SCAN_TYPE_ACTIVE;
    /* DEF-SCAN-002(2026-11-08):BLE 开启时驱动要求默认 active scan time
     * (T4 用例4 串口实锤:自定义 50/100ms 在 BLE notify 活跃时扫描饿死,
     * 30s 无回包 → 客户端级联 SKIP)。0/0 = 交还驱动默认值,共存调度兼容;
     * 无 BLE 时行为不变(驱动默认与本自定义几乎等长)。 */
    scan_cfg.scan_time.active.min = 0;
    scan_cfg.scan_time.active.max = 0;

    /* R-SCAN-3:非阻塞启动 + 有界等 SCAN_DONE。block=true 在共存饿死时
     * 永不返回,会把命令分发任务永久卡死(2026-11-08 09:35 事故)。超时
     * 停扫释放射频 → ESP_ERR_TIMEOUT → 客户端拿到 wifi_scan_failed。 */
    /* 二值信号量(一次性创建):SCAN_DONE 是跨任务信号(事件任务 give、
     * 命令任务 take)——不能用互斥量(优先继承断言:give 者≠持有者即 panic,
     * 2026-11-08 三次 panic 实锤)。 */
    if (s_scan_done_sem == NULL) {
        s_scan_done_sem = xSemaphoreCreateBinaryStatic(&s_scan_done_sem_buf);
    }
    while (xSemaphoreTake(s_scan_done_sem, 0) == pdTRUE) {
    }   /* 排空陈旧计数(上次超时停扫后迟到的事件) */
    err = esp_wifi_scan_start(&scan_cfg, false);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "scan: start failed: %s", esp_err_to_name(err));
        return err;
    }
    if (xSemaphoreTake(s_scan_done_sem, pdMS_TO_TICKS(15000)) != pdTRUE) {
        esp_wifi_scan_stop();
        ESP_LOGW(TAG, "scan: not done in 15s — stopped (BLE coexistence starvation?)");
        return ESP_ERR_TIMEOUT;
    }
    err = esp_wifi_scan_get_ap_records(&number, S_WIFI_SCAN_RECORDS);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "scan: get_ap_records failed: %s", esp_err_to_name(err));
        return err;
    }
    app_wifi_runtime_lock();
    s_wifi.scan_count = number;
    app_wifi_runtime_unlock();
    return ESP_OK;
}

esp_err_t app_wifi_perform_scan(void)
{
    esp_err_t err;

    if (!app_wifi_scan_lock()) {
        return ESP_ERR_INVALID_STATE;   /* R-SCAN-3:锁 20s 未得,回 busy 语义 */
    }
    err = app_wifi_perform_scan_impl();
    app_wifi_scan_unlock();
    return err;
}

esp_err_t app_wifi_perform_scan_command_ex(bool *owner_busy)
{
    esp_err_t err;

    if (owner_busy != NULL) {
        *owner_busy = false;
    }
    /* P3:命令扫描也是 STA 操作——先非阻塞取得 AUTO;忙由 cmd 层映射 conflict */
    if (app_wifi_claim_auto("scan_command") != APP_WIFI_OWNER_ACT_ACCEPT) {
        if (owner_busy != NULL) {
            *owner_busy = true;
        }
        return ESP_ERR_INVALID_STATE;
    }
    if (!app_wifi_wait_connect_task_idle(15000)) {
        app_wifi_owner_release(APP_WIFI_OWNER_EV_RELEASE_AUTO, "scan_command");
        ESP_LOGW(TAG, "scan command: auto-connect task still busy");
        return ESP_ERR_TIMEOUT;
    }
    if (!app_wifi_scan_lock()) {
        /* R-SCAN-3:锁 20s 未得——不进 impl,回 busy 语义 */
        app_wifi_owner_release(APP_WIFI_OWNER_EV_RELEASE_AUTO, "scan_command");
        ESP_LOGW(TAG, "scan command: scan lock busy 20s");
        return ESP_ERR_INVALID_STATE;
    }
    err = app_wifi_perform_scan_impl();
    app_wifi_scan_unlock();
    app_wifi_owner_release(APP_WIFI_OWNER_EV_RELEASE_AUTO, "scan_command");
    return err;
}

esp_err_t app_wifi_perform_scan_command(void)
{
    return app_wifi_perform_scan_command_ex(NULL);
}

/* ---------------------------------------------------------------------------
 * 试连验证(1.3-37):临时换候选 SSID/口令真连一次验证口令正确性。
 * 事件归属由 tryconnect phase + 候选 SSID/BSSID 匹配决定；结束无条件恢复
 * 旧配置并交回常规自动重连路径。调用方(HTTP handler)会阻塞等待结果。
 * ------------------------------------------------------------------------- */
static app_wifi_try_result_t app_wifi_tryconnect_finish(app_wifi_try_result_t result,
                                                        bool restore_old,
                                                        wifi_config_t *old_cfg,
                                                        bool disconnect_candidate)
{
    app_wifi_try_result_t final_result;

    /* 先关闭候选事件写入权限，再 teardown；DONE 期间事件不能改结果。 */
    app_wifi_tryconnect_set_result_done(result);
    final_result = app_wifi_tryconnect_get_result();

    if (disconnect_candidate) {
        app_wifi_mark_disconnect("trial_end");
        esp_wifi_disconnect();
    }
    if (restore_old && old_cfg != NULL) {
        if (esp_wifi_set_config(WIFI_IF_STA, old_cfg) != ESP_OK) {
            ESP_LOGW(TAG, "tryconnect: restore sta config failed");
        }
    }
    s_wifi_sta_connecting = false;
    /* 注意:s_trial_verify_gen 不在此清零 —— worker 在 try_connect_ip 返回后
     * 才读取它;清零点 = 下一个试用 GOT_IP 覆盖(单 op 模型下无串扰) */
    app_wifi_tryconnect_release();
    app_wifi_auto_connect_resume("tryconnect_finish");
    app_wifi_schedule_connect_task(pdMS_TO_TICKS(400), "tryconnect_finish");
    return final_result;
}

/* ---------------------------------------------------------------------------
 * 试连验证(1.3-37):临时换候选 SSID/口令真连一次验证口令正确性。
 * tryconnect 从预扫描开始持有 Wi-Fi 连接操作所有权；旧连接清理、候选启动、
 * 候选连接和 teardown 由 phase 明确分开。候选事件必须匹配候选 SSID/BSSID，
 * 信息不足的事件不能终结候选。结束无条件恢复旧配置并交回自动重连。
 * ------------------------------------------------------------------------- */
static app_wifi_try_result_t app_wifi_try_connect_common(const char *ssid, const char *password,
                                                         uint32_t timeout_ms, bool require_ip,
                                                         bool wifi_only, app_wifi_trial_info_t *info)
{
    wifi_config_t old_cfg = {0};
    wifi_config_t candidate = {0};
    uint16_t scan_count;
    bool ssid_seen = false;
    bool old_connected = false;
    bool old_connecting = false;
    bool candidate_config_set = false;
    EventGroupHandle_t events;
    esp_err_t err;
    int i;

    if (ssid == NULL || ssid[0] == '\0' || strlen(ssid) > 32) {
        return APP_WIFI_TRY_INVALID_ARG;
    }
    if (password == NULL) {
        password = "";
    }

    /* M1 R9 + A8:取得候选所有权之前拒绝(离线/apply 危险段/等待启动)。
     * 只新增一个早期返回;事件归属状态机与正常模式生命周期不变。 */
    if (app_wifi_tryconnect_entry_blocked()) {
        ESP_LOGW(TAG, "tryconnect rejected: wifi config offline/busy");
        return APP_WIFI_TRY_CONFIG_OFFLINE;
    }

    /* ownership 必须在预扫描之前建立；预扫描期间的断连不能进入普通重连。 */
    portENTER_CRITICAL(&s_tryconnect_mux);
    events = s_tryconnect_events;
    if (events == NULL) {
        events = xEventGroupCreateStatic(&s_tryconnect_events_buf);
        s_tryconnect_events = events;
    }
    portEXIT_CRITICAL(&s_tryconnect_mux);
    if (events == NULL) {
        return APP_WIFI_TRY_CONNECT_FAILED;
    }
    xEventGroupClearBits(events, APP_WIFI_TRY_DONE_BIT | APP_WIFI_TRY_OLD_DISC_BIT);
    /* WIFI-OP-RESOURCE-RACE:先按 owner 状态机取得 TRYX(等待上限 12s)。
     * waiter 位在首轮之前置位,期间 AUTO 一律被拒(C1)。 */
    {
        int claim_rc = app_wifi_claim_tryx(APP_WIFI_TRYX_WAIT_MS);

        if (claim_rc == -2) {
            ESP_LOGW(TAG, "tryconnect rejected: CLEANUP_FAILED sticky");
            return APP_WIFI_TRY_CLEANUP_FAILED;
        }
        if (claim_rc != 0) {
            ESP_LOGW(TAG, "tryconnect busy: owner wait timeout (%ums)",
                     (unsigned)APP_WIFI_TRYX_WAIT_MS);
            return APP_WIFI_TRY_BUSY;
        }
    }
    if (!app_wifi_tryconnect_begin(ssid, require_ip, wifi_only)) {
        ESP_LOGW(TAG, "tryconnect busy (phase=%d)", (int)app_wifi_tryconnect_get_phase());
        app_wifi_owner_release(APP_WIFI_OWNER_EV_RELEASE_TRYX, "begin_failed");
        return APP_WIFI_TRY_BUSY;
    }

    /* BLE 救援优先:暂停自动重连,等当前 connect task 退出后再试连。
     * ownership 已建立,期间的断连由 tryconnect helper 消费。 */
    app_wifi_auto_connect_suspend();
    if (!app_wifi_wait_connect_task_idle(15000)) {
        ESP_LOGW(TAG, "tryconnect busy: auto-connect task still running");
        return app_wifi_tryconnect_finish(APP_WIFI_TRY_BUSY, false, NULL, false);
    }

    if (esp_wifi_get_config(WIFI_IF_STA, &old_cfg) != ESP_OK) {
        ESP_LOGW(TAG, "tryconnect: get sta config failed");
        return app_wifi_tryconnect_finish(APP_WIFI_TRY_CONNECT_FAILED, false, NULL, false);
    }

    if (app_wifi_tryconnect_cancel_get()) {
        return app_wifi_tryconnect_finish(APP_WIFI_TRY_CANCELLED, false, NULL, false);
    }

    /* 预检(方案 C→A,P1-10):扫描确认 SSID 在场。隐藏网络扫不到 —— 属预期限制,前端文案说明。
     * 扫描失败不再 fail-open:过渡态扫不到不证明 AP 不存在,更不能进入连接把驱动状态
     * 伪装成 connect_failed。失败间隔 500ms 重试一次(参数类错误不可重试);
     * 两次均失败返回 SCAN_FAILED,不启动候选连接。 */
    {
        esp_err_t scan_err = app_wifi_perform_scan();

        if (app_wifi_tryconnect_cancel_get()) {
            return app_wifi_tryconnect_finish(APP_WIFI_TRY_CANCELLED, false, NULL, false);
        }
        if (scan_err != ESP_OK && scan_err != ESP_ERR_INVALID_ARG) {
            ESP_LOGW(TAG, "tryconnect: pre-scan failed (%s), one retry in 500ms",
                     esp_err_to_name(scan_err));
            vTaskDelay(pdMS_TO_TICKS(500));
            scan_err = app_wifi_perform_scan();
        }
        if (app_wifi_tryconnect_cancel_get()) {
            return app_wifi_tryconnect_finish(APP_WIFI_TRY_CANCELLED, false, NULL, false);
        }
        if (scan_err == ESP_OK) {
            uint8_t candidate_bssid[6] = {0};
            bool candidate_bssid_valid = false;

            app_wifi_runtime_lock();
            scan_count = s_wifi.scan_count;
            app_wifi_runtime_unlock();
            for (i = 0; i < (int)scan_count; i++) {
                const char *seen = NULL;
                int8_t rssi = 0;
                uint8_t auth = 0;

                if (app_wifi_scan_record_at((uint16_t)i, &seen, &rssi, &auth) &&
                    seen != NULL && strcmp(seen, ssid) == 0) {
                    ssid_seen = true;
                    app_wifi_runtime_lock();
                    if ((uint16_t)i < s_wifi.scan_count) {
                        memcpy(candidate_bssid, S_WIFI_SCAN_RECORDS[i].bssid,
                               sizeof(candidate_bssid));
                        candidate_bssid_valid = true;
                    }
                    app_wifi_runtime_unlock();
                    break;
                }
            }
            if (!ssid_seen) {
                ESP_LOGW(TAG, "tryconnect: ssid '%s' not in scan results", ssid);
                return app_wifi_tryconnect_finish(APP_WIFI_TRY_AP_NOT_FOUND,
                                                  false, NULL, false);
            }
            if (candidate_bssid_valid) {
                app_wifi_tryconnect_state_lock();
                memcpy(s_tryconnect_candidate_bssid, candidate_bssid,
                       sizeof(s_tryconnect_candidate_bssid));
                s_tryconnect_candidate_bssid_valid = true;
                app_wifi_tryconnect_state_unlock();
            }
        } else {
            ESP_LOGW(TAG, "tryconnect: pre-scan failed twice (%s), abort before connect",
                     esp_err_to_name(scan_err));
            return app_wifi_tryconnect_finish(APP_WIFI_TRY_SCAN_FAILED,
                                              false, NULL, false);
        }
    }

    app_copy_fixed_bytes(candidate.sta.ssid, sizeof(candidate.sta.ssid), ssid);
    app_copy_fixed_bytes(candidate.sta.password, sizeof(candidate.sta.password), password);
    candidate.sta.threshold.authmode =
        (strlen(password) >= 8) ? APP_WIFI_STA_AUTHMODE_MIN : WIFI_AUTH_OPEN;
    candidate.sta.pmf_cfg.capable = true;
    candidate.sta.pmf_cfg.required = false;
    candidate.sta.scan_method = WIFI_ALL_CHANNEL_SCAN;

    app_wifi_runtime_lock();
    old_connected = s_wifi.sta_connected;
    app_wifi_runtime_unlock();
    old_connecting = s_wifi_sta_connecting;

    app_wifi_tryconnect_set_phase(APP_WIFI_TRY_PHASE_CLEANUP_OLD);
    s_wifi_sta_connecting = true;   /* 抑制 boot monitor 的自动调度 */
    app_wifi_mark_disconnect("trial_switch");
    esp_wifi_disconnect();

    if (old_connected || old_connecting) {
        app_wifi_tryconnect_set_phase(APP_WIFI_TRY_PHASE_WAIT_OLD_DISCONNECT);
        if (xEventGroupWaitBits(events, APP_WIFI_TRY_OLD_DISC_BIT, pdTRUE, pdFALSE,
                                pdMS_TO_TICKS(2000)) == 0) {
            /* 旧链路生命周期未收敛，不能启动候选。 */
            ESP_LOGW(TAG, "tryconnect: old link disconnect not observed, abort");
            return app_wifi_tryconnect_finish(APP_WIFI_TRY_CONNECT_FAILED,
                                              true, &old_cfg, false);
        }
    }

    if (app_wifi_tryconnect_cancel_get()) {
        return app_wifi_tryconnect_finish(APP_WIFI_TRY_CANCELLED, true, &old_cfg, false);
    }

    app_wifi_tryconnect_set_phase(APP_WIFI_TRY_PHASE_CANDIDATE_STARTING);
    err = esp_wifi_set_config(WIFI_IF_STA, &candidate);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "tryconnect: set_config failed: %s", esp_err_to_name(err));
        return app_wifi_tryconnect_finish(APP_WIFI_TRY_CONNECT_FAILED,
                                          true, &old_cfg, false);
    }
    candidate_config_set = true;
    app_wifi_tryconnect_set_phase(APP_WIFI_TRY_PHASE_CANDIDATE_CONNECTING);
    app_wifi_log_sta_cfg("tryconnect", &candidate);
    err = esp_wifi_connect();
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "tryconnect: connect failed: %s", esp_err_to_name(err));
        return app_wifi_tryconnect_finish(APP_WIFI_TRY_CONNECT_FAILED,
                                          true, &old_cfg, candidate_config_set);
    }

    {
        int64_t deadline = app_wifi_now_ms() + (int64_t)timeout_ms;
        bool cancelled = false;

        while (app_wifi_now_ms() < deadline) {
            int64_t remaining = deadline - app_wifi_now_ms();
            TickType_t wait_ticks = pdMS_TO_TICKS(remaining > 100 ? 100 : remaining);
            EventBits_t bits = xEventGroupWaitBits(events, APP_WIFI_TRY_DONE_BIT,
                                                   pdTRUE, pdFALSE, wait_ticks);
            if ((bits & APP_WIFI_TRY_DONE_BIT) != 0) {
                break;
            }
            if (app_wifi_tryconnect_cancel_get()) {
                cancelled = true;
                break;
            }
        }
        if (app_wifi_tryconnect_get_phase() != APP_WIFI_TRY_PHASE_DONE) {
            if (cancelled) {
                app_wifi_tryconnect_set_result_done(APP_WIFI_TRY_CANCELLED);
            } else {
                app_wifi_tryconnect_set_result_done(APP_WIFI_TRY_TIMEOUT);
            }
        }
    }

    if (info) {
        app_wifi_tryconnect_state_lock();
        info->associated = s_tryconnect_associated;
        info->gen = s_trial_verify_gen;
        info->has_ip = s_tryconnect_result == APP_WIFI_TRY_OK && info->gen != 0;
        app_wifi_tryconnect_state_unlock();
    }
    if (wifi_only && info && info->has_ip) {
        /* Check the candidate before mandatory teardown. Never certify the
         * restored AP or a stale GOT_IP. Static addressing needs ARP evidence. */
        app_config_lock();
        bool pinned = s_config.sta_use_static != 0;
        app_config_unlock();
        app_ip_conflict_state_t conflict = APP_IP_CONFLICT_UNKNOWN;
        if (pinned) {
            app_sta_ip_conflict_check_start(info->gen);
            int64_t until = app_wifi_now_ms() + 6000;
            do {
                vTaskDelay(pdMS_TO_TICKS(100));
                app_wifi_runtime_lock();
                conflict = s_wifi.sta_ip_conflict;
                app_wifi_runtime_unlock();
            } while (conflict == APP_IP_CONFLICT_UNKNOWN &&
                     !app_wifi_tryconnect_cancel_get() && app_wifi_now_ms() < until);
        }
        wifi_ap_record_t ap;
        esp_netif_ip_info_t ip;
        app_wifi_try_result_t verdict = APP_WIFI_TRY_OK;
        if (app_wifi_tryconnect_cancel_get()) {
            verdict = APP_WIFI_TRY_CANCELLED;
        } else if (pinned && conflict != APP_IP_CONFLICT_CLEAR) {
            verdict = conflict == APP_IP_CONFLICT_CONFLICT ?
                      APP_WIFI_TRY_IP_CONFLICT : APP_WIFI_TRY_TIMEOUT;
        } else if (!s_sta_netif || esp_netif_get_ip_info(s_sta_netif, &ip) != ESP_OK ||
                   !ip.ip.addr || ip.ip.addr == UINT32_MAX ||
                   esp_wifi_sta_get_ap_info(&ap) != ESP_OK ||
                   strcmp((const char *)ap.ssid, ssid) ||
                   app_wifi_link_generation() != info->gen) {
            info->has_ip = false;
            verdict = APP_WIFI_TRY_CONNECT_FAILED;
        }
        if (verdict != APP_WIFI_TRY_OK) {
            app_wifi_tryconnect_state_lock();
            s_tryconnect_result = verdict;
            app_wifi_tryconnect_state_unlock();
        }
    }

    /* DEF-NET-001 选 B(2026-11-07 裁决):TRY_OK(require_ip) 且候选代次的
     * netcheck 在飞时,拆链有界推迟到判决出炉(上限 25s 具名常量;cancel 立即
     * 打断;无验证在飞立即拆链——纯可连探测时序逐字节不变)。
     * 拆链必然发生不变;推迟期间设备停在候选 AP(P3 预期行为)。
     * 判决经不可变按代次快照交付,worker 只读快照。 */
    uint32_t cand_gen = app_wifi_trial_verify_gen();
    if (require_ip && !wifi_only &&
        app_wifi_tryconnect_get_phase() == APP_WIFI_TRY_PHASE_DONE &&
        app_wifi_tryconnect_get_result() == APP_WIFI_TRY_OK &&
        cand_gen != 0) {
        int64_t waited_ms = 0;
        bool done_ready = app_netcheck_read_done(cand_gen, NULL);
        bool cancelled_flag = false;

        while (!done_ready && !cancelled_flag && waited_ms < APP_NETCHECK_VERIFY_WAIT_MS) {
            vTaskDelay(pdMS_TO_TICKS(100));
            waited_ms += 100;
            done_ready = app_netcheck_read_done(cand_gen, NULL);
            cancelled_flag = app_wifi_tryconnect_cancel_get();
        }
        {
            app_netcheck_defer_action_t act = app_netcheck_defer_step(
                app_netcheck_running_for_gen(cand_gen), done_ready, cancelled_flag,
                waited_ms, APP_NETCHECK_VERIFY_WAIT_MS);
            ESP_LOGI(TAG, "tryconnect verify wait: gen=%u act=%d waited=%lldms",
                     cand_gen, (int)act, (long long)waited_ms);
        }
    }

    /* teardown 必须先锁定 DONE，再断开候选；DONE 期间事件不能覆盖终态。 */
    return app_wifi_tryconnect_finish(APP_WIFI_TRY_CONNECT_FAILED,
                                      true, &old_cfg, candidate_config_set);
}

app_wifi_try_result_t app_wifi_try_connect(const char *ssid, const char *password,
                                           uint32_t timeout_ms)
{
    return app_wifi_try_connect_common(ssid, password, timeout_ms, false, false, NULL);
}

app_wifi_try_result_t app_wifi_try_connect_ip(const char *ssid, const char *password,
                                              uint32_t timeout_ms)
{
    return app_wifi_try_connect_common(ssid, password, timeout_ms, true, false, NULL);
}

app_wifi_try_result_t app_wifi_try_candidate(const char *ssid, const char *password,
                                             uint32_t timeout_ms, bool wifi_only,
                                             app_wifi_trial_info_t *info)
{
    if (!info) return APP_WIFI_TRY_INVALID_ARG;
    *info = (app_wifi_trial_info_t){0};
    return app_wifi_try_connect_common(ssid, password, timeout_ms, true, wifi_only, info);
}

bool app_wifi_try_cancel(void)
{
    bool cancelled = false;

    app_wifi_tryconnect_state_lock();
    if (s_tryconnect_active && s_tryconnect_phase != APP_WIFI_TRY_PHASE_IDLE) {
        s_tryconnect_cancel_requested = true;
        cancelled = true;
    }
    app_wifi_tryconnect_state_unlock();
    return cancelled;
}

/* CLEANUP 结束复位请求种类:仅当 owner 已离开 CLEANUP 且无新的 cleanup 请求 */
static void app_wifi_restart_kind_reset_after_cleanup(void)
{
    app_wifi_tryconnect_state_lock();
    if (s_wifi_owner.owner != APP_WIFI_OWNER_CLEANUP &&
        !s_wifi_owner.cleanup_requested) {
        s_wifi_restart_kind = APP_WIFI_RESTART_APPLY;
        s_wifi_cleanup_started_ms = 0;
    }
    app_wifi_tryconnect_state_unlock();
}

/* CLEANUP 子阶段:apply_cfg ×3(0.5/1/2s),不跑 LKG/DHCP 救援链(B3/D1 统一口径) */
static void app_wifi_restart_run_cleanup(const char *op_id)
{
    static const uint32_t backoff_ms[2] = {500, 1000};
    app_wifi_apply_cfg_t cfg;
    app_wifi_apply_stage_t stage = APP_WIFI_APPLY_STAGE_NONE;
    esp_err_t err = ESP_OK;
    int attempt;

    app_wifi_tryconnect_state_lock();
    if (s_wifi_owner.owner != APP_WIFI_OWNER_CLEANUP) {
        app_wifi_owner_t owner = s_wifi_owner.owner;
        app_wifi_tryconnect_state_unlock();
        ESP_LOGE(TAG, "cleanup run: owner=%s (expected CLEANUP) op=%s",
                 app_wifi_owner_name(owner), op_id);
        app_wifi_restart_kind_reset_after_cleanup();
        return;
    }
    app_wifi_tryconnect_state_unlock();

    /* C2-fencing:入口安全点——abort 已置位则不得开始任何驱动操作 */
    if (app_wifi_owner_cleanup_abort_consume("cleanup_entry")) {
        return;
    }

#ifdef APP_WIFI_FAULT_INJECT
    {   /* R6 注入：有界阻塞 cleanup 入口，用于逼出 12s re-notify / 25s abort 窗口。
         * 计时值与 hook 共享：每 500ms 重新读取剩余量，因此
         *   ① `diag.m1hook clear`（清零 cleanup_hold_ms）可在 ≤500ms 内中断等待；
         *   ② watchdog 置 abort 时提前退出，交给 abort 安全点消费（不等满时长）。
         * 上限 40s，一次性消费，不会永久阻塞。 */
        int remain0 = 0;
        portENTER_CRITICAL(&s_wifi_hook_mux);
        remain0 = s_wifi_hook.cleanup_hold_ms;
        portEXIT_CRITICAL(&s_wifi_hook_mux);
        if (remain0 > 0) {
            ESP_LOGW(TAG, "hook: cleanup hold start %dms op=%s", remain0, op_id);
            for (;;) {
                int remain;
                bool abort_set;
                portENTER_CRITICAL(&s_wifi_hook_mux);
                remain = s_wifi_hook.cleanup_hold_ms;
                if (remain > 0) {
                    s_wifi_hook.cleanup_hold_ms = (remain > 500) ? remain - 500 : 0;
                }
                portEXIT_CRITICAL(&s_wifi_hook_mux);
                app_wifi_tryconnect_state_lock();
                abort_set = (s_wifi_cleanup_abort &&
                             s_wifi_owner.owner == APP_WIFI_OWNER_CLEANUP);
                app_wifi_tryconnect_state_unlock();
                if (remain <= 0) {
                    ESP_LOGW(TAG, "hook: cleanup hold end(released) op=%s", op_id);
                    break;
                }
                if (abort_set) {
                    ESP_LOGW(TAG, "hook: cleanup hold end(abort) op=%s", op_id);
                    break;
                }
                vTaskDelay(pdMS_TO_TICKS(remain > 500 ? 500 : remain));
            }
            /* abort 已置位则立刻在安全点消费，避免继续驱动操作 */
            if (app_wifi_owner_cleanup_abort_consume("cleanup_hold_abort")) {
                return;
            }
        }
    }
#endif

    app_wifi_build_cfg_from_config(&cfg);
    for (attempt = 0; attempt < 3; attempt++) {
        if (attempt > 0) {
            vTaskDelay(pdMS_TO_TICKS(backoff_ms[attempt - 1]));
            /* C2-fencing:失败退避后的安全点(apply_cfg 已返回) */
            if (app_wifi_owner_cleanup_abort_consume("cleanup_backoff")) {
                return;
            }
        }
        stage = APP_WIFI_APPLY_STAGE_NONE;
        err = app_wifi_apply_cfg(&cfg, &stage);
        if (err == ESP_OK) {
            break;
        }
        ESP_LOGW(TAG, "cleanup apply attempt %d/3 failed: %s stage=%d op=%s",
                 attempt + 1, esp_err_to_name(err), (int)stage, op_id);
    }

    if (err == ESP_OK) {
        /* 成功路径:清 abort 与释放 owner 同一临界区(评审条件——
         * 关闭"清 abort 后、释放前"被 monitor 再次置位的窗口) */
        bool abort_discarded;

        app_wifi_tryconnect_state_lock();
        abort_discarded = s_wifi_cleanup_abort;
        s_wifi_cleanup_abort = false;
        (void)app_wifi_owner_step_locked(APP_WIFI_OWNER_EV_CLEANUP_DONE, NULL);
        s_wifi_cleanup_started_ms = 0;
        s_wifi_restart_kind = APP_WIFI_RESTART_APPLY;
        app_wifi_tryconnect_state_unlock();
        app_wifi_set_cfg_state(cfg.sta_use_static ? APP_NET_CFG_STATE_STATIC
                                                  : APP_NET_CFG_STATE_DHCP);
        ESP_LOGI(TAG, "cleanup complete op=%s attempts=%d%s",
                 op_id, attempt + 1,
                 abort_discarded ? " (watchdog abort discarded: apply succeeded)" : "");
    } else {
        /* 失败路径:原子"检查 abort + FAILED 转换"(评审条件——无抢占窗口) */
        if (!app_wifi_owner_cleanup_abort_consume("cleanup_failed")) {
            (void)app_wifi_owner_step_ev(APP_WIFI_OWNER_EV_CLEANUP_FAIL, "cleanup_failed");
            ESP_LOGE(TAG, "cleanup failed op=%s stage=%d err=%s attempts=3",
                     op_id, (int)stage, esp_err_to_name(err));
        }
    }
    app_wifi_restart_kind_reset_after_cleanup();
}

static void app_wifi_restart_task_fn(void *arg)
{
    (void)arg;
    for (;;) {
        BaseType_t notified;
        app_wifi_apply_cfg_t cfg;
        app_wifi_apply_stage_t stage = APP_WIFI_APPLY_STAGE_NONE;
        esp_err_t err;
        app_wifi_restart_kind_t kind;
        char op_id[24];

        notified = xTaskNotifyWaitIndexed(0, 0, ULONG_MAX, NULL, portMAX_DELAY);
        if (notified != pdPASS) {
            continue;
        }
        vTaskDelay(pdMS_TO_TICKS(250));

        app_wifi_tryconnect_state_lock();
        kind = s_wifi_restart_kind;
        /* S6 兜底：owner 已在 CLEANUP 时，无论 kind 是什么都必须走 cleanup，
         * 防止任何未来记账缺口再次把 owner 永久留在 CLEANUP。 */
        if (s_wifi_owner.owner == APP_WIFI_OWNER_CLEANUP &&
            kind != APP_WIFI_RESTART_CLEANUP) {
            kind = APP_WIFI_RESTART_CLEANUP;
            s_wifi_restart_kind = APP_WIFI_RESTART_CLEANUP;
            if (s_wifi_cleanup_started_ms == 0) {
                s_wifi_cleanup_started_ms = app_wifi_now_ms();
            }
            ESP_LOGW(TAG, "restart: kind corrected to CLEANUP (owner=CLEANUP)");
        }
        app_copy_string(op_id, sizeof(op_id), s_wifi_restart_op_id);
        app_wifi_tryconnect_state_unlock();

        if (kind == APP_WIFI_RESTART_CLEANUP) {
            app_wifi_restart_run_cleanup(op_id);
            continue;
        }

        /* ---- APPLY 路径(原逻辑不变) ---- */
        /* A8:claim OP_APPLY —— 遇 tryconnect 有界等待 15s,超时放弃本轮 */
        if (!app_wifi_op_claim_apply(15000)) {
            continue;   /* APPLY_BUSY_TRYX 已记录;不算配置失败,不进恢复链 */
        }
        /* M1 R6/A8:离线态先确认 quiesce(不清门控);超限拒绝本轮 */
        if (!app_wifi_recover_quiesce()) {
            app_wifi_op_release_apply();
            continue;
        }
        app_wifi_build_cfg_from_config(&cfg);
        ESP_LOGI(TAG, "apply_begin mode=%s source=runtime_restart",
                 cfg.sta_use_static ? "static" : "dhcp");
        err = app_wifi_apply_cfg(&cfg, &stage);
        if (err == ESP_OK) {
            /* LKG 已由 apply_cfg 成功出口统一 capture(A5);门控已在
             * STA_START 处理器内释放(A8) */
            app_wifi_set_cfg_state(cfg.sta_use_static ? APP_NET_CFG_STATE_STATIC
                                                      : APP_NET_CFG_STATE_DHCP);
            app_wifi_op_release_apply();
            continue;
        }
        if (stage == APP_WIFI_APPLY_STAGE_NONE) {
            /* A5/A8:drain 放弃 —— 不算配置应用失败,不进恢复链 */
            ESP_LOGW(TAG, "restart apply abandoned (drain)");
            app_wifi_op_release_apply();
            continue;
        }
        /* 运行期 re-apply 失败走统一恢复链:LKG → DHCP 救援 → 离线(M1-03);
         * 恢复链全程持有 OP_APPLY,避免 tryconnect 在链中途插入。 */
        app_wifi_record_apply_failure(stage, err, cfg.sta_use_static);
        app_wifi_recover_from_apply_failure(&cfg);
        app_wifi_op_release_apply();
    }
}

/* 仅唤醒/创建,不改请求种类(B5:调度时刻由调用方打印;这里只做通知) */
static bool app_wifi_restart_wake(void)
{
    TaskHandle_t h;
    BaseType_t rt;

#ifdef APP_WIFI_FAULT_INJECT
    {   /* S6 R4 注入：仅当"确实要走 cleanup 唤醒"时消耗并返回失败，
         * 避免普通 APPLY restart 误消耗注入（评审 P1）。 */
        bool target;

        app_wifi_tryconnect_state_lock();
        target = (s_wifi_owner.owner == APP_WIFI_OWNER_CLEANUP &&
                  s_wifi_restart_kind == APP_WIFI_RESTART_CLEANUP);
        app_wifi_tryconnect_state_unlock();
        if (target) {
            bool fail = false;
            portENTER_CRITICAL(&s_wifi_hook_mux);
            if (s_wifi_hook.restart_wake_fail > 0) {
                s_wifi_hook.restart_wake_fail--;
                fail = true;
            }
            portEXIT_CRITICAL(&s_wifi_hook_mux);
            if (fail) {
                ESP_LOGW(TAG, "hook: restart_wake forced fail (R4 injection, cleanup path)");
                return false;
            }
        } else {
            ESP_LOGD(TAG, "hook: restart_wake_fail armed but not cleanup path, skipped");
        }
    }
#endif
    app_wifi_restart_lock();
    h = (TaskHandle_t)s_wifi.restart_task;
    if (h != NULL) {
        app_wifi_restart_unlock();
        xTaskNotifyGive(h);
        return true;
    }
    app_wifi_restart_unlock();
    rt = xTaskCreate(app_wifi_restart_task_fn, "wifi_restart", 4096, NULL, 5, &h);
    if (rt != pdPASS) {
        ESP_LOGE(TAG, "Failed to create wifi_restart task");
        return false;
    }
    app_wifi_restart_lock();
    if (s_wifi.restart_task == NULL) {
        s_wifi.restart_task = h;
    }
    app_wifi_restart_unlock();
    xTaskNotifyGive(h);
    return true;
}

static bool app_wifi_restart_with_intent(const char *intent)
{
    app_wifi_tryconnect_state_lock();
    if (s_wifi_owner.owner != APP_WIFI_OWNER_CLEANUP &&
        !s_wifi_owner.cleanup_requested) {
        s_wifi_restart_kind = APP_WIFI_RESTART_APPLY;
        app_copy_string(s_wifi_restart_op_id, sizeof(s_wifi_restart_op_id), "");
    }
    app_wifi_tryconnect_state_unlock();
    app_wifi_mark_disconnect(intent);
    bool ok = app_wifi_restart_wake();
    if (!ok) app_wifi_mark_disconnect(NULL);
    return ok;
}

bool app_wifi_schedule_restart(void)
{
    return app_wifi_restart_with_intent("config_apply");
}

bool app_wifi_user_reconnect(void)
{
    return app_wifi_restart_with_intent("user_reconnect");
}

void app_wifi_restart_task(void *arg)
{
    (void)arg;
    app_wifi_schedule_restart();
}

void app_start_wifi(void)
{
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    const char *hostname = app_get_hostname();

    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    s_sta_netif = esp_netif_create_default_wifi_sta();

    /* hostname 与 storage 属非致命配置,失败降级告警,不中止启动 */
    {
        esp_err_t hostname_err = esp_netif_set_hostname(s_sta_netif, hostname);
        if (hostname_err != ESP_OK) {
            ESP_LOGW(TAG, "set sta hostname failed: %s", esp_err_to_name(hostname_err));
        }
    }

    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    if (s_wifi_start_events == NULL) {
        s_wifi_start_events = xEventGroupCreateStatic(&s_wifi_start_events_buf);
        if (s_wifi_start_events == NULL) {
            ESP_LOGE(TAG, "create start event group failed (apply will fail-closed)");
        }
    }
    {
        esp_err_t storage_err = esp_wifi_set_storage(WIFI_STORAGE_RAM);
        if (storage_err != ESP_OK) {
            ESP_LOGW(TAG, "set wifi storage RAM failed: %s", esp_err_to_name(storage_err));
        }
    }
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, &app_wifi_event_handler, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, &app_wifi_event_handler, NULL));
    /* DEF-NET-001:验证收尾由 netcheck 任务回调 wifi(清 mask/退避或标记换网) */
    app_netcheck_set_observer(app_wifi_netcheck_on_result);
    app_wifi_mark_profiles_dirty();
    if (s_wifi_boot_monitor_task == NULL) {
        if (xTaskCreate(app_wifi_boot_monitor_task_fn, "wifi_boot_monitor", 4096,
                        NULL, 5, &s_wifi_boot_monitor_task) != pdPASS) {
            s_wifi_boot_monitor_task = NULL;
            ESP_LOGE(TAG, "Failed to create wifi_boot_monitor task "
                          "(STA failure will stay STA for BLE rescue)");
        }
    }

    /* AP/APSTA 已移除:旧 NVS 的 net_mode 迁移为 STA,避免重启后进入无配置通道的 AP。 */
    {
        bool changed = false;
        app_config_lock();
        if (s_config.net_mode != NET_MODE_STA) {
            s_config.net_mode = NET_MODE_STA;
            changed = true;
        }
        app_config_unlock();
        if (changed) {
            app_config_lock();
            esp_err_t save_err = app_config_save(&s_config);
            app_config_unlock();
            if (save_err != ESP_OK) {
                ESP_LOGW(TAG, "force STA migration save failed: %s", esp_err_to_name(save_err));
            } else {
                ESP_LOGW(TAG, "legacy net_mode forced to STA (AP/APSTA removed)");
            }
        }
    }
    /* M1-01:启动路径移除 ESP_ERROR_CHECK abort —— 静态/配置应用失败按
     * 恢复动作处理(LKG→DHCP 救援→离线),BLE 救援始终可用,不重启循环。 */
    app_wifi_boot_apply_or_recover();
}
