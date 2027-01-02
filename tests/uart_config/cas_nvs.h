#pragma once
/* Run production app_config_save against a single, staged NVS blob. */
#include "config_revision.h"
#define CONFIG_AUTH_DEFAULT_USERNAME "fixture"
#define CONFIG_AUTH_DEFAULT_PASSWORD "fixture"
#define app_auth_hash_password(...) ((void)0)
#define APP_NAMESPACE "iothub"
#define APP_CONFIG_KEY "runtime_cfg"
#define APP_CONFIG_MAGIC 0x494f5448UL
#define APP_CONFIG_VERSION 11
#define NVS_READWRITE 1
#define ESP_ERR_NVS_NOT_FOUND 0x1102
typedef int nvs_handle_t;
static app_config_t staged;
static bool commit_error, read_error;
static esp_err_t nvs_open(const char *ns, int mode, nvs_handle_t *h)
{
    assert(!strcmp(ns, APP_NAMESPACE) && mode == NVS_READWRITE);
    *h = 1;
    return ESP_OK;
}
static esp_err_t nvs_get_blob(int h, const char *key, void *dst, size_t *size)
{
    assert(h && !strcmp(key, APP_CONFIG_KEY));
    if (read_error) return ESP_FAIL;
    if (!saves) return ESP_ERR_NVS_NOT_FOUND;
    if (!dst) { *size = sizeof(stored); return ESP_OK; }
    assert(*size == sizeof(stored));
    memcpy(dst, &stored, sizeof(stored));
    return ESP_OK;
}
static esp_err_t nvs_set_blob(int h, const char *key, const void *src, size_t size)
{
    assert(h && !strcmp(key, APP_CONFIG_KEY) && size == sizeof(stored));
    if (fail_save) return ESP_FAIL;
    memcpy(&staged, src, size);
    return ESP_OK;
}
static esp_err_t nvs_commit(int h)
{
    assert(h);
    if (commit_error) return ESP_FAIL;
    stored = staged;
    saves++;
    return ESP_OK;
}
static void nvs_close(int h) { assert(h); }
static void esp_fill_random(void *p, size_t n)
{
    static unsigned seed;
    memset(p, ++seed, n);
}
static void app_cloud_changed_locked(const app_config_t *cfg) { (void)cfg; }
