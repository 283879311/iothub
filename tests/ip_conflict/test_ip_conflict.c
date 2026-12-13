/* Host tests for the static-IP conflict tri-state policy (M2-03). */
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "ip_conflict.h"

static int g_failures;

static void report(const char *name, bool ok)
{
    printf("%s=%s\n", name, ok ? "PASS" : "FAIL");
    if (!ok) {
        g_failures++;
    }
}

int main(void)
{
    report("EV_NONE_UNKNOWN",
           app_ip_conflict_decide(APP_IP_CONFLICT_EV_NONE) == APP_IP_CONFLICT_UNKNOWN);
    report("EV_NO_ARP_CLEAR",
           app_ip_conflict_decide(APP_IP_CONFLICT_EV_NO_ARP_ENTRY) == APP_IP_CONFLICT_CLEAR);
    report("EV_OWN_MAC_CLEAR",
           app_ip_conflict_decide(APP_IP_CONFLICT_EV_OWN_MAC) == APP_IP_CONFLICT_CLEAR);
    report("EV_FOREIGN_CONFLICT",
           app_ip_conflict_decide(APP_IP_CONFLICT_EV_FOREIGN_MAC) == APP_IP_CONFLICT_CONFLICT);
    report("EV_MAC_UNAVAILABLE_UNKNOWN",
           app_ip_conflict_decide(APP_IP_CONFLICT_EV_MAC_UNAVAILABLE) == APP_IP_CONFLICT_UNKNOWN);

    report("NAME_UNKNOWN", strcmp(app_ip_conflict_state_name(APP_IP_CONFLICT_UNKNOWN), "unknown") == 0);
    report("NAME_CLEAR", strcmp(app_ip_conflict_state_name(APP_IP_CONFLICT_CLEAR), "clear") == 0);
    report("NAME_CONFLICT", strcmp(app_ip_conflict_state_name(APP_IP_CONFLICT_CONFLICT), "conflict") == 0);
    report("NAME_INVALID_UNKNOWN",
           strcmp(app_ip_conflict_state_name((app_ip_conflict_state_t)99), "unknown") == 0);

    report("STATE_VALUES_DISTINCT",
           APP_IP_CONFLICT_UNKNOWN != APP_IP_CONFLICT_CLEAR &&
           APP_IP_CONFLICT_CLEAR != APP_IP_CONFLICT_CONFLICT);

    printf("RESULT: %s (%d failures)\n",
           g_failures == 0 ? "PASS" : "FAIL", g_failures);
    return g_failures == 0 ? 0 : 1;
}
