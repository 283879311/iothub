#pragma once

#include <stdbool.h>
#include <stdint.h>

/* 静态 STA 的 DNS 应用计划（M2-02 纯逻辑，不依赖 IDF/lwip，供 Host 测试）。
 *
 * 产品语义：
 *   - 空串 = 该槽位不使用 DNS，应用时写入 0.0.0.0 清除，不残留旧值；
 *   - 非空 = 按配置写入；解析失败则整个计划无效（配置校验应已拦截）。
 *   - 计划总是包含 MAIN 与 BACKUP 两个槽位，保证“设置/清除”行为一致。
 */

typedef enum {
    STA_DNS_ACTION_CLEAR = 0,   /* 写入 0.0.0.0 */
    STA_DNS_ACTION_SET,
} sta_dns_action_t;

typedef struct {
    sta_dns_action_t action;
    uint32_t addr;              /* host-order 数值；仅 SET 有效 */
} sta_dns_slot_t;

typedef struct {
    sta_dns_slot_t main_dns;
    sta_dns_slot_t backup_dns;
} sta_dns_plan_t;

/* 解析非空 DNS 字符串为 host-order 数值；返回 false 表示格式非法。 */
typedef bool (*sta_dns_parse_fn)(const char *text, uint32_t *addr_host_order);

/* 构建静态 DNS 计划。返回 false 表示非空字段解析失败（out 不保证有效）。 */
bool sta_dns_plan_build(const char *dns1, const char *dns2,
                        sta_dns_parse_fn parse, sta_dns_plan_t *out);

/* DHCP 模式启动前的清除计划：MAIN/BACKUP 均为 CLEAR。 */
void sta_dns_plan_clear(sta_dns_plan_t *out);
