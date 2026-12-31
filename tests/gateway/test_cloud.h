#pragma once
#include "nvs.h"

/* No external NVS, broker or radio. Keep only the derived record. */
static uint8_t flash[256];
static size_t flash_len;
static unsigned cloud_writes;
static bool flash_full;

#if APP_TB_OTA_INSTALL
static uint8_t journal[256];
static size_t journal_len;
static bool journal_write_fail, journal_read_fail, journal_commit_fail;
#endif
esp_err_t nvs_open(const char *ns, int mode, nvs_handle_t *h)
{
    assert(!strcmp(ns, "iothub"));
    *h = mode;
    return ESP_OK;
}
esp_err_t nvs_get_blob(nvs_handle_t h, const char *k, void *p, size_t *len)
{
#if APP_TB_OTA_INSTALL
    if (!strcmp(k, "tb_ota_v1")) {
        if (journal_read_fail) return ESP_FAIL;
        if (!journal_len) return ESP_ERR_NVS_NOT_FOUND;
        assert(h == NVS_READONLY && *len >= journal_len);
        memcpy(p,journal,journal_len);
        *len = journal_len;
        return ESP_OK;
    }
#endif
    assert(h == NVS_READONLY && !strcmp(k, "tb_app_v1"));
    if (!flash_len) return ESP_ERR_NVS_NOT_FOUND;
    assert(*len >= flash_len);
    memcpy(p, flash, flash_len);
    *len = flash_len;
    return ESP_OK;
}
esp_err_t nvs_set_blob(nvs_handle_t h, const char *k, const void *p, size_t n)
{
#if APP_TB_OTA_INSTALL
    if (!strcmp(k, "tb_ota_v1")) {
        assert(h == NVS_READWRITE && n <= sizeof(journal));
        if (journal_write_fail) return ESP_FAIL;
        memcpy(journal,p,n);
        journal_len = n;
        return ESP_OK;
    }
#endif
    assert(h == NVS_READWRITE && !strcmp(k, "tb_app_v1") && n <= sizeof(flash));
    if (flash_full) return ESP_FAIL;
    ++cloud_writes;
    memcpy(flash, p, n);
    flash_len = n;
    return ESP_OK;
}
esp_err_t nvs_erase_key(nvs_handle_t h, const char *k)
{
#if APP_TB_OTA_INSTALL
    if (!strcmp(k, "tb_ota_v1")) {
        assert(h == NVS_READWRITE);
        journal_len = 0;
        return ESP_OK;
    }
#endif
    assert(h == NVS_READWRITE && !strcmp(k, "tb_app_v1"));
    flash_len = 0;
    return ESP_OK;
}
esp_err_t nvs_commit(nvs_handle_t h)
{
    assert(h == NVS_READWRITE);
#if APP_TB_OTA_INSTALL
    if (journal_commit_fail) return ESP_FAIL;
#endif
    return ESP_OK;
}
void nvs_close(nvs_handle_t h) { (void)h; }

void app_auth_hash_password(const uint8_t *salt, size_t n, const char *password, uint8_t *out)
{
    EVP_MD_CTX *ctx = EVP_MD_CTX_new();
    unsigned len;
    assert(ctx && EVP_DigestInit_ex(ctx, EVP_sha256(), NULL));
    assert(EVP_DigestUpdate(ctx, salt, n) && EVP_DigestUpdate(ctx, password, strlen(password)));
    assert(EVP_DigestFinal_ex(ctx, out, &len) && len == 32);
    EVP_MD_CTX_free(ctx);
}

static void check_cloud(int version)
{
    cJSON *root = cJSON_CreateObject();
    app_config_lock();
    assert(app_cloud_add_locked(root));
    app_config_unlock();
    cJSON *cloud = GET(root, "cloud");
    assert(cJSON_IsTrue(GET(cloud, "configured")) == (version != 0));
    assert(cJSON_IsTrue(GET(cloud, "device_token_binding")) == (APP_CLOUD_DEVICE != 0));
    assert(!GET(cloud, "device_token"));
    assert(!GET(cloud, "api_key") && !GET(cloud, "mqtt_token") && !GET(cloud, "source"));
    if (version) {
        assert(!strcmp(cJSON_GetStringValue(GET(cloud, "provider")), "thingsboard"));
        assert(!strcmp(cJSON_GetStringValue(GET(cloud, "device_uuid")), "11111111-1111-4111-8111-111111111111"));
        assert(!strcmp(cJSON_GetStringValue(GET(cloud, "api_host")), "192.0.2.27"));
        assert(cJSON_GetNumberValue(GET(cloud, "api_port")) == 8100);
        assert(cJSON_IsFalse(GET(cloud, "api_tls")));
        assert(cJSON_GetNumberValue(GET(cloud, "binding_version")) == version);
    } else {
        assert(!GET(cloud, "device_uuid"));
    }
    cJSON_Delete(root);
}

static void cloud_reply(const char *response)
{
    char topic[56];
    snprintf(topic, sizeof(topic), APP_MQTT_BINDING_RESPONSE "%u", (unsigned)s_cloud_request);
    int len = (int)strlen(response);
    fragment(topic, response, 1, 0, len);
    fragment(NULL, response + 1, len - 1, 1, len);
}

static void test_cloud(void)
{
    static const char reply1[] =
        "{\"shared\":{\"app_device_uuid\":\"11111111-1111-4111-8111-111111111111\","
        "\"app_api_host\":\"192.0.2.27\",\"app_api_port\":8100,\"app_api_tls\":false,"
        "\"app_device_name\":\"Example\",\"app_binding_version\":1,\"api_key\":\"ignored\","
        "\"data\":\"QUJD\"}}";
    static const char live[] = "{\"app_api_port\":8100,\"data\":\"QUJD\"}";
    app_config_t cfg = { .mqtt_backend="tb_selfhost", .mqtt_port=21883, .mqtt_host="192.0.2.10" };
    strcpy(cfg.mqtt_token, "fixture-device");
    tb = true;
    routes(0, 0, 1);
    clear_output();
    app_cloud_load_locked(&cfg);
    s_cloud_generation = app_cloud_generation_locked();
    assert(s_cloud_generation);
    check_cloud(0);
    s_cloud_subscription = 23;
    app_mqtt_attributes_subscribed(s_mqtt.client, 22, "\1", 1);
    assert(!s_cloud_pending);
    app_mqtt_attributes_subscribed(s_mqtt.client, 23, "\1", 1);
    assert(s_cloud_pending && s_cloud_subscription == -1);
    cloud_reply(reply1);
    drain();
    expect(UART, NULL, 0);
    check_cloud(1);
    assert(cloud_writes == 1);
    const char *unrelated = "{\"app_unrelated\":true}";
    publish("v1/devices/me/attributes", unrelated, strlen(unrelated));
    assert(!s_cloud_pending);
    app_mqtt_request_binding(s_mqtt.client);
    char old[56];
    snprintf(old, sizeof(old), APP_MQTT_BINDING_RESPONSE "%u", (unsigned)s_cloud_request);
    publish("v1/devices/me/attributes", live, strlen(live));
    drain();
    expect(UART, (const uint8_t *)"ABC", 3);
    publish(old, "{}", 2);
    assert(s_cloud_pending);
    cloud_reply(reply1);
    check_cloud(1);
    assert(cloud_writes == 1);
    cloud_reply("{}");
    check_cloud(1);
    app_cloud_load_locked(&cfg);
    check_cloud(1);
    uint32_t previous = s_cloud_generation;
    s_cloud_generation = app_cloud_generation_locked();
    app_mqtt_request_binding(s_mqtt.client);
    cloud_reply("{\"shared\":{\"app_device_uuid\":\"bad\"}}");
    check_cloud(1);
    app_mqtt_request_binding(s_mqtt.client);
    cloud_reply("{\"shared\":{}}");
    check_cloud(0);
    assert(!flash_len);
    cJSON *packet = cJSON_Parse(reply1);
    app_cloud_accept(previous, packet);
    check_cloud(0);
    flash_full = true;
    app_cloud_accept(s_cloud_generation, packet);
    check_cloud(1);
    assert(!flash_len);
    flash_full = false;
    app_cloud_accept(s_cloud_generation, packet);
    assert(flash_len && cloud_writes == 2);
    app_cmd_context_t ble_ctx = app_cmd_ctx_entry(APP_CMD_SOURCE_BLE);
    app_cmd_context_t mqtt_ctx = app_cmd_ctx_entry(APP_CMD_SOURCE_MQTT);
    assert(!app_cmd_v1_allowed(&mqtt_ctx, "cloud.bind"));
    assert(app_cmd_v1_allowed(&ble_ctx, "cloud.bind") == (APP_CLOUD_TEST != 0));
    assert(!app_cmd_v1_allowed(&mqtt_ctx, "cloud.bind_device"));
    assert(app_cmd_v1_allowed(&ble_ctx, "cloud.bind_device") == (APP_CLOUD_DEVICE != 0));
#if APP_CLOUD_DEVICE
    cJSON *device = app_cloud_bind_device(&cfg, true, true);
    assert(!strcmp(GET(device, "state")->valuestring, "change_password") && !GET(device, "device_token"));
    cJSON_Delete(device);
    device = app_cloud_bind_device(&cfg, false, false);
    assert(!strcmp(GET(device, "state")->valuestring, "offline") && !GET(device, "device_token"));
    cJSON_Delete(device);
    device = app_cloud_bind_device(&cfg, false, true);
    assert(!strcmp(GET(device, "state")->valuestring, "ready"));
    assert(!strcmp(GET(device, "device_token")->valuestring, cfg.mqtt_token));
    assert(!strcmp(GET(device, "device_uuid")->valuestring, GET(GET(packet, "shared"), "app_device_uuid")->valuestring));
    assert(!GET(device, "api_key") && !GET(device, "expires_at"));
    cJSON_Delete(device);
    app_cloud_wait_for_sync();
    device = app_cloud_bind_device(&cfg, false, true);
    assert(!strcmp(GET(device, "state")->valuestring, "no_binding") && !GET(device, "device_token"));
    cJSON_Delete(device);
    app_cloud_accept(s_cloud_generation, packet);
    assert(cloud_writes == 2);
    puts("PASS M1-11 device binding, BLE scope, factory password, sync and offline gates");
#endif
#if APP_CLOUD_TEST
    uint8_t saved[sizeof flash];
    memcpy(saved, flash, sizeof flash);
    cJSON *shared = GET(packet, "shared");
    cJSON_AddStringToObject(shared, "app_api_key",
        "11111111-1111-4111-8111-111111111111|192.0.2.27|8100|1|2000000000|test-only");
    app_cloud_accept(s_cloud_generation, packet);
    check_cloud(1);
    assert(!memcmp(saved, flash, sizeof flash) && cloud_writes == 2);
    cJSON *r = app_cloud_bind(true, true);
    assert(!strcmp(GET(r,"state")->valuestring, "change_password") && !GET(r,"api_key"));
    cJSON_Delete(r);
    r = app_cloud_bind(false, false);
    assert(!GET(r,"api_key"));
    cJSON_Delete(r);
    r = app_cloud_bind(false, true);
    assert(!strcmp(GET(r,"api_key")->valuestring, "test-only"));
    cJSON_Delete(r);
    app_cloud_clear_grant();
    r = app_cloud_bind(false, true);
    assert(!GET(r,"api_key"));
    cJSON_Delete(r);
    cJSON_SetNumberValue(GET(shared, "app_api_port"), 8200);
    app_cloud_accept(s_cloud_generation, packet);
    r = app_cloud_bind(false, true);
    assert(!GET(r,"api_key"));
    cJSON_Delete(r);
    puts("PASS M1-05 BLE-only grant, factory password, RAM lifetime and target checks");
#endif
    strcpy(cfg.mqtt_token, "different-fixture");
    app_cloud_load_locked(&cfg);
    check_cloud(0);
    app_cloud_changed_locked(&cfg);
    assert(!flash_len);
    app_cloud_accept(s_cloud_generation, packet);
    check_cloud(0);
    cJSON_Delete(packet);
    s_cloud_generation = 0;
    tb = false;
    clear_output();
    puts("PASS M1-04 cloud sync, cached BLE fields, stale replies and historical data isolation");
}
