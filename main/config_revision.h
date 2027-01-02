#pragma once
#include <string.h>
#include "config.h"

/* M1-12: the v11 record remains exactly the same size. Neither old AP
 * string can become nonempty. Old images scrub the marker on downgrade. */
typedef struct {
    uint8_t tag[8];
    uint8_t instance[8];
    uint32_t mqtt;
} app_revision_t;

static const uint8_t APP_REV_TAG[8] = {0,'I','O','T','R','E','V',1};
_Static_assert(sizeof(app_revision_t) == 20, "revision format");
_Static_assert(sizeof(app_revision_t) <= sizeof(((app_config_t *)0)->reserved_ap_password),
               "revision exceeds reserved bytes");

static inline app_revision_t app_revision_read(const app_config_t *cfg)
{
    app_revision_t rev;
    memcpy(&rev, cfg->reserved_ap_password, sizeof(rev));
    if (memcmp(rev.tag, APP_REV_TAG, sizeof(rev.tag)) || !rev.mqtt)
        return (app_revision_t){0};
    return rev;
}

static inline void app_revision_store(app_config_t *cfg, const app_revision_t *rev)
{
    memset(cfg->reserved_ap_ssid, 0, sizeof(cfg->reserved_ap_ssid));
    memset(cfg->reserved_ap_password, 0, sizeof(cfg->reserved_ap_password));
    memcpy(cfg->reserved_ap_password, rev, sizeof(*rev));
}

static inline void app_revision_format(const app_revision_t *rev, char text[17])
{
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < sizeof(rev->instance); i++) {
        text[2*i] = digits[rev->instance[i] >> 4];
        text[2*i+1] = digits[rev->instance[i] & 15];
    }
    text[16] = 0;
}
