#pragma once

#include <stdbool.h>

/* 静态 IP 冲突状态（M2-03 纯策略，不依赖 IDF/lwip，供 Host 测试）。
 *
 * 三态语义：
 *   UNKNOWN  = 未检查、检查失败、无法判定（含自身 MAC 读取失败、任务创建失败）
 *   CLEAR    = 检查完成且无冲突
 *   CONFLICT = 检查完成且有其它设备应答本机 IP
 */

typedef enum {
    APP_IP_CONFLICT_UNKNOWN = 0,
    APP_IP_CONFLICT_CLEAR,
    APP_IP_CONFLICT_CONFLICT,
} app_ip_conflict_state_t;

/* ARP 检查得到的证据；NONE 表示检查未完成或前置失败。 */
typedef enum {
    APP_IP_CONFLICT_EV_NONE = 0,        /* 未检查/前置失败/任务未启动 */
    APP_IP_CONFLICT_EV_NO_ARP_ENTRY,    /* 检查完成,无 ARP 应答 */
    APP_IP_CONFLICT_EV_OWN_MAC,         /* 检查完成,应答为自身 MAC */
    APP_IP_CONFLICT_EV_FOREIGN_MAC,     /* 检查完成,应答为其它 MAC */
    APP_IP_CONFLICT_EV_MAC_UNAVAILABLE, /* 无法读取自身 MAC,不能判定 */
} app_ip_conflict_evidence_t;

app_ip_conflict_state_t app_ip_conflict_decide(app_ip_conflict_evidence_t evidence);

/* 稳定的对外字符串：unknown|clear|conflict。 */
const char *app_ip_conflict_state_name(app_ip_conflict_state_t state);
