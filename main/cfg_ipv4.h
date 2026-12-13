#pragma once

#include <stdbool.h>
#include <stdint.h>

/* 静态 IPv4 跨字段校验的纯逻辑（不依赖 IDF/lwip，供 Host 测试）。
 * 所有地址参数均为 host-order 数值：0xAABBCCDD 表示 A.B.C.D。
 *
 * 产品规则（M2-01）：
 *   - 掩码必须是连续前缀且前缀长度 1..30；/31、/32 不支持；
 *   - 静态 IP / 网关必须是单播地址（排除 0.0.0.0/8 This network、
 *     127.0.0.0/8 环回、224.0.0.0/4 组播、240.0.0.0/4 Reserved，
 *     后者包含 255.255.255.255）；
 *   - IP 与网关必须同子网、互不相同；
 *   - IP 与网关均不得是所在子网的网络地址或广播地址。
 */
typedef enum {
    CFG_IPV4_OK = 0,
    CFG_IPV4_ERR_MASK_NOT_CONTIGUOUS,
    CFG_IPV4_ERR_MASK_PREFIX_UNSUPPORTED,   /* /31、/32 */
    CFG_IPV4_ERR_IP_NOT_UNICAST,
    CFG_IPV4_ERR_GW_NOT_UNICAST,
    CFG_IPV4_ERR_IP_EQ_GATEWAY,
    CFG_IPV4_ERR_NOT_SAME_SUBNET,
    CFG_IPV4_ERR_IP_NETWORK,
    CFG_IPV4_ERR_IP_BROADCAST,
    CFG_IPV4_ERR_GW_NETWORK,
    CFG_IPV4_ERR_GW_BROADCAST,
} cfg_ipv4_reason_t;

/* 校验一组静态 IPv4 参数；返回 CFG_IPV4_OK 或首个命中的原因。 */
cfg_ipv4_reason_t cfg_ipv4_check_static(uint32_t ip, uint32_t gw, uint32_t mask);

/* 稳定的英文错误串，供 config_apply 的 err 输出使用。 */
const char *cfg_ipv4_reason_str(cfg_ipv4_reason_t reason);
