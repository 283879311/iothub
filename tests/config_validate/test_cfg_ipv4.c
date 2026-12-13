/* Host tests for the pure static-IPv4 validator (M2-01).
 *
 * Covers mask contiguity/prefix support, same-subnet, network/broadcast,
 * unicast constraints and the IP==gateway rule.  Addresses are host-order
 * literals: A(192,168,1,10) == 0xC0A8010A.
 */
#include <stdint.h>
#include <stdio.h>

#include "cfg_ipv4.h"

#define A(a, b, c, d) (((uint32_t)(a) << 24) | ((uint32_t)(b) << 16) | \
                       ((uint32_t)(c) << 8) | (uint32_t)(d))

typedef struct {
    const char *name;
    uint32_t ip;
    uint32_t gw;
    uint32_t mask;
    cfg_ipv4_reason_t want;
} tc_t;

static int g_failures;

static void check_case(const tc_t *t)
{
    cfg_ipv4_reason_t got = cfg_ipv4_check_static(t->ip, t->gw, t->mask);

    if (got != t->want) {
        printf("%s=FAIL (want %d got %d)\n", t->name, (int)t->want, (int)got);
        g_failures++;
    } else {
        printf("%s=PASS\n", t->name);
    }
}

int main(void)
{
    static const tc_t cases[] = {
        /* valid combinations */
        {"OK_SLASH24", A(192, 168, 1, 10), A(192, 168, 1, 1),
         A(255, 255, 255, 0), CFG_IPV4_OK},
        {"OK_SLASH16", A(10, 1, 2, 3), A(10, 1, 0, 1),
         A(255, 255, 0, 0), CFG_IPV4_OK},
        {"OK_SLASH30_HOST2", A(192, 168, 1, 2), A(192, 168, 1, 1),
         A(255, 255, 255, 252), CFG_IPV4_OK},
        {"OK_SLASH30_HOST1", A(192, 168, 1, 1), A(192, 168, 1, 2),
         A(255, 255, 255, 252), CFG_IPV4_OK},
        {"OK_SLASH23_UPPER_HOST", A(192, 168, 0, 255), A(192, 168, 1, 1),
         A(255, 255, 254, 0), CFG_IPV4_OK},
        {"OK_SLASH8", A(10, 0, 0, 1), A(10, 0, 0, 2),
         A(255, 0, 0, 0), CFG_IPV4_OK},
        {"OK_SLASH1", A(10, 0, 0, 1), A(10, 0, 0, 2),
         A(128, 0, 0, 0), CFG_IPV4_OK},

        /* netmask contiguity and prefix support */
        {"MASK_NONCONTIG_FF00FF00", A(192, 168, 1, 10), A(192, 168, 1, 1),
         A(255, 0, 255, 0), CFG_IPV4_ERR_MASK_NOT_CONTIGUOUS},
        {"MASK_NONCONTIG_FFFF00FF", A(192, 168, 1, 10), A(192, 168, 1, 1),
         A(255, 255, 0, 255), CFG_IPV4_ERR_MASK_NOT_CONTIGUOUS},
        {"MASK_NONCONTIG_FFFFFF01", A(192, 168, 1, 10), A(192, 168, 1, 1),
         A(255, 255, 255, 1), CFG_IPV4_ERR_MASK_NOT_CONTIGUOUS},
        {"MASK_ZERO", A(192, 168, 1, 10), A(192, 168, 1, 1),
         A(0, 0, 0, 0), CFG_IPV4_ERR_MASK_NOT_CONTIGUOUS},
        {"MASK_SLASH32", A(192, 168, 1, 10), A(192, 168, 1, 1),
         A(255, 255, 255, 255), CFG_IPV4_ERR_MASK_PREFIX_UNSUPPORTED},
        {"MASK_SLASH31", A(192, 168, 1, 10), A(192, 168, 1, 11),
         A(255, 255, 255, 254), CFG_IPV4_ERR_MASK_PREFIX_UNSUPPORTED},

        /* ip / gateway relationship */
        {"IP_EQ_GATEWAY", A(192, 168, 1, 10), A(192, 168, 1, 10),
         A(255, 255, 255, 0), CFG_IPV4_ERR_IP_EQ_GATEWAY},
        {"GW_OTHER_SUBNET", A(192, 168, 1, 10), A(192, 168, 2, 1),
         A(255, 255, 255, 0), CFG_IPV4_ERR_NOT_SAME_SUBNET},
        {"IP_NETWORK_SLASH24", A(192, 168, 1, 0), A(192, 168, 1, 1),
         A(255, 255, 255, 0), CFG_IPV4_ERR_IP_NETWORK},
        {"IP_BROADCAST_SLASH24", A(192, 168, 1, 255), A(192, 168, 1, 1),
         A(255, 255, 255, 0), CFG_IPV4_ERR_IP_BROADCAST},
        {"GW_NETWORK_SLASH24", A(192, 168, 1, 10), A(192, 168, 1, 0),
         A(255, 255, 255, 0), CFG_IPV4_ERR_GW_NETWORK},
        {"GW_BROADCAST_SLASH24", A(192, 168, 1, 10), A(192, 168, 1, 255),
         A(255, 255, 255, 0), CFG_IPV4_ERR_GW_BROADCAST},
        {"IP_NETWORK_SLASH30", A(192, 168, 1, 0), A(192, 168, 1, 1),
         A(255, 255, 255, 252), CFG_IPV4_ERR_IP_NETWORK},
        {"IP_BROADCAST_SLASH30", A(192, 168, 1, 3), A(192, 168, 1, 1),
         A(255, 255, 255, 252), CFG_IPV4_ERR_IP_BROADCAST},
        {"GW_NETWORK_SLASH30", A(192, 168, 1, 2), A(192, 168, 1, 0),
         A(255, 255, 255, 252), CFG_IPV4_ERR_GW_NETWORK},
        {"GW_BROADCAST_SLASH30", A(192, 168, 1, 1), A(192, 168, 1, 3),
         A(255, 255, 255, 252), CFG_IPV4_ERR_GW_BROADCAST},
        {"IP_BROADCAST_SLASH23", A(192, 168, 1, 255), A(192, 168, 0, 1),
         A(255, 255, 254, 0), CFG_IPV4_ERR_IP_BROADCAST},

        /* unicast constraints */
        {"IP_MULTICAST", A(224, 0, 0, 1), A(192, 168, 1, 1),
         A(255, 255, 255, 0), CFG_IPV4_ERR_IP_NOT_UNICAST},
        {"IP_MULTICAST_HIGH", A(239, 255, 255, 255), A(192, 168, 1, 1),
         A(255, 255, 255, 0), CFG_IPV4_ERR_IP_NOT_UNICAST},
        {"IP_LOOPBACK", A(127, 0, 0, 1), A(127, 0, 0, 1),
         A(255, 0, 0, 0), CFG_IPV4_ERR_IP_NOT_UNICAST},
        {"IP_ZERO", A(0, 0, 0, 0), A(192, 168, 1, 1),
         A(255, 255, 255, 0), CFG_IPV4_ERR_IP_NOT_UNICAST},
        {"IP_RESERVED_0_8", A(0, 0, 0, 1), A(192, 168, 1, 1),
         A(255, 255, 255, 0), CFG_IPV4_ERR_IP_NOT_UNICAST},
        {"IP_RESERVED_240_4", A(240, 0, 0, 1), A(192, 168, 1, 1),
         A(255, 255, 255, 0), CFG_IPV4_ERR_IP_NOT_UNICAST},
        {"GW_RESERVED_0_8", A(192, 168, 1, 10), A(0, 0, 0, 1),
         A(255, 255, 255, 0), CFG_IPV4_ERR_GW_NOT_UNICAST},
        {"GW_RESERVED_240_4", A(192, 168, 1, 10), A(240, 0, 0, 1),
         A(255, 255, 255, 0), CFG_IPV4_ERR_GW_NOT_UNICAST},
        {"IP_LIMITED_BROADCAST", A(255, 255, 255, 255), A(192, 168, 1, 1),
         A(255, 255, 255, 0), CFG_IPV4_ERR_IP_NOT_UNICAST},
        {"GW_MULTICAST", A(192, 168, 1, 10), A(224, 0, 0, 1),
         A(255, 255, 255, 0), CFG_IPV4_ERR_GW_NOT_UNICAST},
        {"GW_LOOPBACK", A(192, 168, 1, 10), A(127, 0, 0, 1),
         A(255, 255, 255, 0), CFG_IPV4_ERR_GW_NOT_UNICAST},
        {"GW_LIMITED_BROADCAST", A(192, 168, 1, 10), A(255, 255, 255, 255),
         A(255, 255, 255, 0), CFG_IPV4_ERR_GW_NOT_UNICAST},
    };
    size_t i;
    static const cfg_ipv4_reason_t all_reasons[] = {
        CFG_IPV4_OK,
        CFG_IPV4_ERR_MASK_NOT_CONTIGUOUS,
        CFG_IPV4_ERR_MASK_PREFIX_UNSUPPORTED,
        CFG_IPV4_ERR_IP_NOT_UNICAST,
        CFG_IPV4_ERR_GW_NOT_UNICAST,
        CFG_IPV4_ERR_IP_EQ_GATEWAY,
        CFG_IPV4_ERR_NOT_SAME_SUBNET,
        CFG_IPV4_ERR_IP_NETWORK,
        CFG_IPV4_ERR_IP_BROADCAST,
        CFG_IPV4_ERR_GW_NETWORK,
        CFG_IPV4_ERR_GW_BROADCAST,
    };

    for (i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        check_case(&cases[i]);
    }
    for (i = 0; i < sizeof(all_reasons) / sizeof(all_reasons[0]); i++) {
        if (cfg_ipv4_reason_str(all_reasons[i]) == NULL) {
            printf("REASON_STR_%d=FAIL\n", (int)all_reasons[i]);
            g_failures++;
        }
    }
    printf("REASON_STR_ALL=PASS\n");
    printf("RESULT: %s (%d failures)\n",
           g_failures == 0 ? "PASS" : "FAIL", g_failures);
    return g_failures == 0 ? 0 : 1;
}
