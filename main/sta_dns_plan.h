#pragma once

#include <stdbool.h>
#include <stdint.h>

/* 静态 STA 的 DNS 应用计划（M2-02 纯逻辑，不依赖 IDF/lwip，供 Host 测试）。
 *
 * 产品语义（2026-12-13 修正）：
 *   - 空串 = 该槽位不再写入（SKIP），保持运行态现状；
 *     IDF 的 esp_netif_set_dns_info() 明确拒绝 ANY(0.0.0.0) 参数，
 *     无法用 0.0.0.0 清除；static→DHCP 的残留 DNS 记为已知限制。
 *   - 非空 = 按配置写入；解析失败则整个计划无效（配置校验应已拦截）。
 */

typedef enum {
    STA_DNS_ACTION_SKIP = 0,    /* 空串:不调用 set_dns,保持现状 */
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
