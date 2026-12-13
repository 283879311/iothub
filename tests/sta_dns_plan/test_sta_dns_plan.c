/* Host tests for the static STA DNS plan (M2-02). */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "sta_dns_plan.h"

static int g_failures;

static void report(const char *name, bool ok)
{
    printf("%s=%s\n", name, ok ? "PASS" : "FAIL");
    if (!ok) {
        g_failures++;
    }
}

static bool fake_parse(const char *text, uint32_t *out)
{
    if (text != NULL && strcmp(text, "good1") == 0) {
        *out = 0x0A000001u;
        return true;
    }
    if (text != NULL && strcmp(text, "good2") == 0) {
        *out = 0x0A000002u;
        return true;
    }
    return false;
}

int main(void)
{
    sta_dns_plan_t plan;

    /* both empty: both slots cleared */
    memset(&plan, 0xAA, sizeof(plan));
    report("BUILD_EMPTY_OK", sta_dns_plan_build("", "", fake_parse, &plan));
    report("EMPTY_MAIN_CLEAR", plan.main_dns.action == STA_DNS_ACTION_CLEAR);
    report("EMPTY_MAIN_ZERO", plan.main_dns.addr == 0);
    report("EMPTY_BACKUP_CLEAR", plan.backup_dns.action == STA_DNS_ACTION_CLEAR);
    report("EMPTY_BACKUP_ZERO", plan.backup_dns.addr == 0);

    /* NULL is treated as empty */
    report("BUILD_NULL_OK", sta_dns_plan_build(NULL, NULL, fake_parse, &plan));
    report("NULL_BOTH_CLEAR",
           plan.main_dns.action == STA_DNS_ACTION_CLEAR &&
           plan.backup_dns.action == STA_DNS_ACTION_CLEAR);

    /* main only */
    report("BUILD_MAIN_ONLY_OK", sta_dns_plan_build("good1", "", fake_parse, &plan));
    report("MAIN_ONLY_SET", plan.main_dns.action == STA_DNS_ACTION_SET);
    report("MAIN_ONLY_ADDR", plan.main_dns.addr == 0x0A000001u);
    report("MAIN_ONLY_BACKUP_CLEAR", plan.backup_dns.action == STA_DNS_ACTION_CLEAR);

    /* backup only */
    report("BUILD_BACKUP_ONLY_OK", sta_dns_plan_build("", "good2", fake_parse, &plan));
    report("BACKUP_ONLY_CLEAR_MAIN", plan.main_dns.action == STA_DNS_ACTION_CLEAR);
    report("BACKUP_ONLY_SET", plan.backup_dns.action == STA_DNS_ACTION_SET);
    report("BACKUP_ONLY_ADDR", plan.backup_dns.addr == 0x0A000002u);

    /* both set */
    report("BUILD_BOTH_OK", sta_dns_plan_build("good1", "good2", fake_parse, &plan));
    report("BOTH_MAIN_SET", plan.main_dns.action == STA_DNS_ACTION_SET &&
           plan.main_dns.addr == 0x0A000001u);
    report("BOTH_BACKUP_SET", plan.backup_dns.action == STA_DNS_ACTION_SET &&
           plan.backup_dns.addr == 0x0A000002u);

    /* invalid non-empty input invalidates the plan */
    report("BUILD_BAD_MAIN_REJECT", !sta_dns_plan_build("bad", "", fake_parse, &plan));
    report("BUILD_BAD_BACKUP_REJECT", !sta_dns_plan_build("", "bad", fake_parse, &plan));
    report("BUILD_NULL_PARSE_REJECT", !sta_dns_plan_build("good1", "", NULL, &plan));

    /* explicit clear plan used on the DHCP path */
    memset(&plan, 0x55, sizeof(plan));
    sta_dns_plan_clear(&plan);
    report("CLEAR_PLAN_MAIN", plan.main_dns.action == STA_DNS_ACTION_CLEAR &&
           plan.main_dns.addr == 0);
    report("CLEAR_PLAN_BACKUP", plan.backup_dns.action == STA_DNS_ACTION_CLEAR &&
           plan.backup_dns.addr == 0);

    printf("RESULT: %s (%d failures)\n",
           g_failures == 0 ? "PASS" : "FAIL", g_failures);
    return g_failures == 0 ? 0 : 1;
}
