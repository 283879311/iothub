#include "ip_conflict.h"

app_ip_conflict_state_t app_ip_conflict_decide(app_ip_conflict_evidence_t evidence)
{
    switch (evidence) {
    case APP_IP_CONFLICT_EV_NO_ARP_ENTRY:
    case APP_IP_CONFLICT_EV_OWN_MAC:
        return APP_IP_CONFLICT_CLEAR;
    case APP_IP_CONFLICT_EV_FOREIGN_MAC:
        return APP_IP_CONFLICT_CONFLICT;
    case APP_IP_CONFLICT_EV_NONE:
    case APP_IP_CONFLICT_EV_MAC_UNAVAILABLE:
    default:
        /* 无法判定就是 UNKNOWN，不得伪装成 CLEAR 或 CONFLICT。 */
        return APP_IP_CONFLICT_UNKNOWN;
    }
}

const char *app_ip_conflict_state_name(app_ip_conflict_state_t state)
{
    switch (state) {
    case APP_IP_CONFLICT_CLEAR:
        return "clear";
    case APP_IP_CONFLICT_CONFLICT:
        return "conflict";
    case APP_IP_CONFLICT_UNKNOWN:
    default:
        return "unknown";
    }
}
