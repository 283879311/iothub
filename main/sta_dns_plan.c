#include "sta_dns_plan.h"

#include <stddef.h>

static bool sta_dns_slot_from_text(const char *text, sta_dns_parse_fn parse,
                                   sta_dns_slot_t *out)
{
    if (text == NULL || text[0] == '\0') {
        /* IDF 拒绝 set_dns(ANY)，空槽只能保持现状，不能清除。 */
        out->action = STA_DNS_ACTION_SKIP;
        out->addr = 0;
        return true;
    }
    if (parse == NULL) {
        return false;
    }
    out->action = STA_DNS_ACTION_SET;
    out->addr = 0;
    return parse(text, &out->addr);
}

bool sta_dns_plan_build(const char *dns1, const char *dns2,
                        sta_dns_parse_fn parse, sta_dns_plan_t *out)
{
    if (out == NULL) {
        return false;
    }
    if (!sta_dns_slot_from_text(dns1, parse, &out->main_dns)) {
        return false;
    }
    if (!sta_dns_slot_from_text(dns2, parse, &out->backup_dns)) {
        return false;
    }
    return true;
}
