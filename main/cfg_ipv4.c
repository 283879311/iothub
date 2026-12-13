#include "cfg_ipv4.h"

/* 掩码必须是 1 的连续前缀（从最高位开始）且非 0。
 * 例：255.255.255.0 (0xFFFFFF00) 合法；255.0.255.0 / 255.255.255.1 非法。 */
static bool cfg_ipv4_mask_contiguous(uint32_t mask)
{
    uint32_t inv;

    if (mask == 0) {
        return false;
    }
    inv = ~mask;
    /* inv 必须是低位的连续 1（即 inv & (inv+1) == 0）。 */
    return (inv & (inv + 1U)) == 0;
}

/* /31、/32 不支持：没有可用的网络/广播地址语义，静态 STA 同子网规则
 * 也无意义；产品明确只接受 /1../30。 */
static bool cfg_ipv4_prefix_supported(uint32_t mask)
{
    return mask != 0xFFFFFFFFU && mask != 0xFFFFFFFEU;
}

static bool cfg_ipv4_is_unicast(uint32_t addr)
{
    if ((addr & 0xFF000000U) == 0) {
        return false;                      /* 0.0.0.0/8 This network（协议保留） */
    }
    if ((addr & 0xF0000000U) == 0xE0000000U) {
        return false;                      /* 224.0.0.0/4 组播 */
    }
    if ((addr & 0xF0000000U) == 0xF0000000U) {
        return false;                      /* 240.0.0.0/4 Reserved（含 255.255.255.255） */
    }
    if ((addr & 0xFF000000U) == 0x7F000000U) {
        return false;                      /* 127.0.0.0/8 环回 */
    }
    return true;
}

cfg_ipv4_reason_t cfg_ipv4_check_static(uint32_t ip, uint32_t gw, uint32_t mask)
{
    uint32_t network;
    uint32_t broadcast;

    if (!cfg_ipv4_mask_contiguous(mask)) {
        return CFG_IPV4_ERR_MASK_NOT_CONTIGUOUS;
    }
    if (!cfg_ipv4_prefix_supported(mask)) {
        return CFG_IPV4_ERR_MASK_PREFIX_UNSUPPORTED;
    }
    if (!cfg_ipv4_is_unicast(ip)) {
        return CFG_IPV4_ERR_IP_NOT_UNICAST;
    }
    if (!cfg_ipv4_is_unicast(gw)) {
        return CFG_IPV4_ERR_GW_NOT_UNICAST;
    }
    if (ip == gw) {
        return CFG_IPV4_ERR_IP_EQ_GATEWAY;
    }
    network = ip & mask;
    broadcast = network | ~mask;
    if ((gw & mask) != network) {
        return CFG_IPV4_ERR_NOT_SAME_SUBNET;
    }
    if (ip == network) {
        return CFG_IPV4_ERR_IP_NETWORK;
    }
    if (ip == broadcast) {
        return CFG_IPV4_ERR_IP_BROADCAST;
    }
    if (gw == network) {
        return CFG_IPV4_ERR_GW_NETWORK;
    }
    if (gw == broadcast) {
        return CFG_IPV4_ERR_GW_BROADCAST;
    }
    return CFG_IPV4_OK;
}

const char *cfg_ipv4_reason_str(cfg_ipv4_reason_t reason)
{
    switch (reason) {
    case CFG_IPV4_OK:
        return "ok";
    case CFG_IPV4_ERR_MASK_NOT_CONTIGUOUS:
        return "sta_static_netmask not contiguous";
    case CFG_IPV4_ERR_MASK_PREFIX_UNSUPPORTED:
        return "sta_static_netmask prefix /31 or /32 not supported";
    case CFG_IPV4_ERR_IP_NOT_UNICAST:
        return "sta_static_ip must be a unicast address";
    case CFG_IPV4_ERR_GW_NOT_UNICAST:
        return "sta_static_gateway must be a unicast address";
    case CFG_IPV4_ERR_IP_EQ_GATEWAY:
        return "sta_static_ip equals sta_static_gateway";
    case CFG_IPV4_ERR_NOT_SAME_SUBNET:
        return "sta_static_gateway not in sta_static_ip subnet";
    case CFG_IPV4_ERR_IP_NETWORK:
        return "sta_static_ip is network address";
    case CFG_IPV4_ERR_IP_BROADCAST:
        return "sta_static_ip is broadcast address";
    case CFG_IPV4_ERR_GW_NETWORK:
        return "sta_static_gateway is network address";
    case CFG_IPV4_ERR_GW_BROADCAST:
        return "sta_static_gateway is broadcast address";
    default:
        return "invalid static ip configuration";
    }
}
