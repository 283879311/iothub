/* ThingsBoard firmware assignment metadata. This module performs no I/O. */
#include "ota_tb.h"

#include <string.h>

static const char *field(const cJSON *object, const char *name)
{
    return cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(object, name));
}

bool app_ota_tb_changed(const cJSON *live)
{
    static const char *const keys[] = {
        "fw_title", "fw_version", "fw_size", "fw_checksum", "fw_checksum_algorithm", "fw_url"
    };
    if (!cJSON_IsObject(live)) return false;
    for (size_t i = 0; i < sizeof(keys) / sizeof(keys[0]); ++i) {
        if (cJSON_GetObjectItemCaseSensitive(live, keys[i])) return true;
    }
    return false;
}

bool app_ota_tb_add_current(cJSON *telemetry, const char *version)
{
    return version && *version &&
           cJSON_AddStringToObject(telemetry, "current_fw_title", APP_OTA_TB_TITLE) &&
           cJSON_AddStringToObject(telemetry, "current_fw_version", version);
}

/* Release label is exactly three decimal components with no leading zeroes.
 * Development git-describe strings can report their identity but cannot be targets. */
static bool release_version(const char *s)
{
    if (!s || strlen(s) >= sizeof(((app_ota_tb_target_t *)0)->version)) return false;
    for (int part = 0; part < 3; ++part) {
        if (part && *s++ != '.') return false;
        const char *start = s;
        while (*s >= '0' && *s <= '9') ++s;
        if (s == start || (*start == '0' && s - start > 1)) return false;
    }
    return *s == '\0';
}

app_ota_tb_result_t app_ota_tb_parse(const cJSON *response, const char *running,
                                     size_t capacity, app_ota_tb_target_t *target)
{
    memset(target, 0, sizeof(*target));
    /* ThingsBoard can omit the shared object for an empty selection. */
    if (cJSON_IsObject(response) && !response->child) return OTA_TB_UNASSIGNED;
    const cJSON *shared = cJSON_GetObjectItemCaseSensitive(response, "shared");
    if (!cJSON_IsObject(shared)) return OTA_TB_INVALID;
    if (!app_ota_tb_changed(shared)) return OTA_TB_UNASSIGNED;
    const cJSON *url = cJSON_GetObjectItemCaseSensitive(shared, "fw_url");
    if (url && !cJSON_IsNull(url) && (!cJSON_IsString(url) || url->valuestring[0]))
        return OTA_TB_EXTERNAL_URL;

    const char *title = field(shared, "fw_title");
    const char *version = field(shared, "fw_version");
    if (!title || !release_version(version)) return OTA_TB_INVALID;
    if (strcmp(title, APP_OTA_TB_TITLE)) return OTA_TB_WRONG_PRODUCT;
    const cJSON *size = cJSON_GetObjectItemCaseSensitive(shared, "fw_size");
    if (!cJSON_IsNumber(size) || size->valueint <= 0 ||
        size->valuedouble != size->valueint || (size_t)size->valueint > capacity)
        return OTA_TB_SIZE_ERROR;

    const char *algorithm = field(shared, "fw_checksum_algorithm");
    const char *hash = field(shared, "fw_checksum");
    if (!algorithm || (strcmp(algorithm, "SHA256") && strcmp(algorithm, "SHA-256")) ||
        !hash || strlen(hash) != 64 || strspn(hash, "0123456789abcdefABCDEF") != 64)
        return OTA_TB_BAD_CHECKSUM;

    strcpy(target->version, version);
    target->size = (uint32_t)size->valueint;
    strcpy(target->sha256, hash);
    return running && !strcmp(running, version) ? OTA_TB_CURRENT : OTA_TB_DIFFERENT;
}

const char *app_ota_tb_status(app_ota_tb_result_t result)
{
    switch (result) {
    case OTA_TB_UNASSIGNED:    return "unassigned";
    case OTA_TB_EXTERNAL_URL:  return "external_url_unsupported";
    case OTA_TB_WRONG_PRODUCT: return "wrong_product";
    case OTA_TB_SIZE_ERROR:    return "bad_size";
    case OTA_TB_BAD_CHECKSUM:  return "bad_checksum_metadata";
    case OTA_TB_CURRENT:       return "current";
    case OTA_TB_DIFFERENT:     return "different";
    default:                   return "invalid_metadata";
    }
}
