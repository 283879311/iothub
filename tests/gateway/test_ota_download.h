#pragma once

static void dl_subscribe(void)
{
    ota_dl_subscriptions(51, 52, 53);
    for (int i = 53; i >= 51; --i)
        app_mqtt_attributes_subscribed(s_mqtt.client, i, "\1", 1);
}

static void dl_response_for(uint32_t request, const uint8_t *bytes, size_t len, const char *version)
{
    uint8_t digest[32];
    unsigned n;
    assert(EVP_Digest(bytes, len, digest, &n, EVP_sha256(), NULL) && n == 32);
    char hex[65];
    for (unsigned i = 0; i < n; ++i) sprintf(hex + 2*i, "%02X", digest[i]);
    char topic[64], body[384];
    assert(request);
    snprintf(topic, sizeof(topic), APP_MQTT_BINDING_RESPONSE "%u", (unsigned)request);
    int size = snprintf(body, sizeof(body),
        "{\"shared\":{\"fw_title\":\"iothub-esp32\",\"fw_version\":\"%s\","
        "\"fw_size\":%u,\"fw_checksum_algorithm\":\"SHA256\",\"fw_checksum\":\"%s\"}}",
        version, (unsigned)len, hex);
    assert(size > 0 && (size_t)size < sizeof(body));
    publish(topic, body, size);
}

static void dl_response(const uint8_t *bytes, size_t len, const char *version)
{
    dl_response_for(s_ota_request, bytes, len, version);
}

static void dl_snapshot(const uint8_t *bytes, size_t len, const char *version)
{
    app_mqtt_request_ota(s_mqtt.client);
    dl_response(bytes, len, version);
}

static void dl_reply(unsigned id, unsigned index, const uint8_t *bytes, int len)
{
    char topic[56];
    snprintf(topic, sizeof(topic), "v2/fw/response/%u/chunk/%u", id, index);
    if (len == 0) fragment(topic, NULL, 0, 0, 0);
    else publish(topic, bytes, len);
}

#include "test_ota_progress.h"

#if APP_TB_OTA_INSTALL
#include "test_ota_install.h"
#else
static void dl_roundtrip(size_t count)
{
    uint8_t *data = malloc(count);
    assert(data);
    for (size_t i = 0; i < count; ++i) data[i] = (uint8_t)(i*73 + i/2048);
    unsigned before = chunk_requests;
    dl_snapshot(data, count, "1.3.2");
    unsigned samples = rx_samples;
    assert(chunk_requests == before + 1 && !request_chunk && strstr(rx_report, "receiving"));
    unsigned id = request_id, index = 0;
    for (size_t off = 0; off < count; off += 2048) {
        int n = count-off < 2048 ? (int)(count-off) : 2048;
        assert(request_id == id && request_chunk == index);
        dl_reply(id, index++, data+off, n);
    }
    assert(request_chunk == index && chunk_requests == before + index + 1);
    assert(!strstr(rx_report, "sha256_ok"));
    assert(metric("ota_progress") == 95 && metric("ota_rx_bytes") <= count);
    if (count >= 20 * OTA_DL_BLOCK) assert(rx_samples == samples + 19);
    dl_reply(id, index, NULL, 0);
    assert(strstr(rx_report, "sha256_ok") && !strstr(rx_report, "fw_state"));
    assert(metric("ota_progress") == 100 && metric("ota_rx_bytes") == count);
    char key[48];
    snprintf(key, sizeof(key), "\"ota_rx_bytes\":%u,", (unsigned)count);
    assert(strstr(rx_report, key));
    dl_reply(id, index, NULL, 0);
    ota_dl_disconnect();
    dl_subscribe();
    dl_snapshot(data, count, "1.3.2");
    assert(chunk_requests == before + index + 1 && strstr(rx_report, "sha256_ok"));
    free(data);
}

static void test_ota_download(void)
{
    tb = true;
    clear_output();
    routes(0, 0, 3);
    chunk_requests = 0;
    uint8_t data[2050] = {0xff,0,0x13};
    s_ota_ready = true;
    ota_dl_subscriptions(51, 52, 53);
    dl_snapshot(data, 2049, "1.3.2");
    assert(!chunk_requests);
    app_mqtt_attributes_subscribed(s_mqtt.client, 52, "\x80", 1);
    assert(!chunk_requests && strstr(rx_report, "subscription_failed"));
    dl_subscribe();
    dl_snapshot(data, 2049, "1.3.0");
    assert(!chunk_requests && strstr(rx_report, "idle"));
    dl_snapshot(data, 2049, "1.3.2");
    unsigned old = request_id;
    assert(chunk_requests == 1);
    dl_reply(old, 1, data, 1);
    dl_reply(old+1, 0, data, 2048);
    char topic[56];
    snprintf(topic, sizeof(topic), "v2/fw/response/%u/chunk/0", old);
    event_t e = {s_mqtt.client, topic, (const char *)data, (int)strlen(topic),
                 2048, 0, 2048, 7, true};
    app_mqtt_receive_data(&e);
    e.retain = false;
    e.client = &e;
    app_mqtt_receive_data(&e);
    assert(chunk_requests == 1 && request_chunk == 0);
    dl_reply(old, 0, data, 2048);
    dl_reply(old, 0, data, 2048);
    assert(chunk_requests == 2 && request_chunk == 1);
    dl_snapshot(data, 2049, "1.3.2"); /* same target keeps the accepted prefix */
    assert(chunk_requests == 2);
    const char delta[] = "{\"fw_size\":2050}";
    publish("v1/devices/me/attributes", delta, sizeof(delta)-1);
    dl_reply(old, 1, data, 1);
    assert(chunk_requests == 2);
    dl_snapshot(data, 2050, "1.3.3");
    assert(chunk_requests == 3 && request_id != old && !request_chunk);
    dl_reply(old, 1, NULL, 0);
    assert(strstr(rx_report, "receiving"));
    dl_reply(request_id, 0, NULL, 0);
    assert(strstr(rx_report, "early_end"));
    dl_snapshot(data, 2050, "1.3.3");
    dl_reply(request_id, 0, data, 2047);
    assert(strstr(rx_report, "chunk_size_error"));
    dl_snapshot(data, 2050, "1.3.3");
    dl_reply(request_id, 0, data, 2048);
    dl_reply(request_id, 1, data, 3);
    assert(strstr(rx_report, "chunk_size_error"));
    dl_snapshot(data, 2050, "1.3.3");
    dl_reply(request_id, 0, data, 2048);
    dl_reply(request_id, 1, data, 2); /* first byte differs from tail */
    dl_reply(request_id, 2, NULL, 0);
    assert(strstr(rx_report, "checksum_mismatch"));
    assert(metric("ota_progress") < 100);
    dl_snapshot(data, 2050, "1.3.3");
    old = request_id;
    dl_reply(old, 0, data, 2048);
    ota_dl_disconnect();
    dl_subscribe();
    dl_snapshot(data, 2050, "1.3.3");
    assert(request_id != old && request_chunk == 0);
    dl_reply(old, 1, data, 2);
    assert(request_chunk == 0);
    publish(OTA_DL_ERROR, "error", 5);
    assert(strstr(rx_report, "server_error"));
    unsigned before = chunk_requests;
    dl_subscribe();
    dl_snapshot(data, 2050, "1.3.3");
    assert(chunk_requests == before);
    deny_chunk = true;
    dl_snapshot(data, 2050, "1.3.4");
    deny_chunk = false;
    old = request_id;
    for (int i = 0; i < 11; ++i) ota_tick();
    assert(request_id == old && !request_chunk && chunk_requests == before + 2);
    dl_reply(old, 0, data, 2048);
    dl_snapshot(data, 2048, "1.3.0");
    dl_reply(old, 1, data, 2);
    assert(strstr(rx_report, "idle"));
    app_mqtt_request_ota(s_mqtt.client);
    snprintf(topic, sizeof(topic), APP_MQTT_BINDING_RESPONSE "%u", (unsigned)s_ota_request);
    before = chunk_requests;
    for (int i = 0; i < 21; ++i) ota_tick();
    assert(strstr(rx_report, "metadata_timeout"));
    publish(topic, assignment, sizeof(assignment)-1);
    assert(chunk_requests == before && strstr(rx_report, "metadata_timeout"));

    /* When the snapshot arrives before the last grant, wait for all filters. */
    ota_dl_subscriptions(51, 52, 53);
    dl_snapshot(data, 2050, "1.3.4");
    app_mqtt_attributes_subscribed(s_mqtt.client, 53, "\1", 1);
    app_mqtt_attributes_subscribed(s_mqtt.client, 51, "\1", 1);
    assert(chunk_requests == before);
    app_mqtt_attributes_subscribed(s_mqtt.client, 52, "\1", 1);
    assert(chunk_requests == before + 1 && request_chunk == 0);
    app_mqtt_request_ota(s_mqtt.client);
    snprintf(topic, sizeof(topic), APP_MQTT_BINDING_RESPONSE "%u", (unsigned)s_ota_request);
    publish(topic, "{}", 2);
    assert(strstr(rx_report, "idle"));
    dl_reply(request_id, 0, data, 2048);
    assert(chunk_requests == before + 1);
    dl_roundtrip(1);
    dl_roundtrip(2048);
    dl_roundtrip(4097);
    dl_roundtrip(1190000);
    dl_roundtrip(0x1e0000);
    drain();
    expect(UART, NULL, 0);
    expect(BLE, NULL, 0);
    expect(MQTT, NULL, 0);
    puts("PASS OTA-02 MQTT fragments, EOF, SHA-256, reassignment, reconnect and 1920 KiB");

    app_ota_tb_target_t t = {.version="1.3.5", .size=2048};
    memset(t.sha256, 'a', 64);
    uint32_t now = UINT32_MAX-100;
    ota_dl_action_t a = ota_dl_assign(&t, now);
    assert(a.request);
    assert(!ota_dl_poll(now + OTA_DL_WAIT_MS-1).request);
    for (unsigned i = 0; i < OTA_DL_RETRIES; ++i) {
        now += OTA_DL_WAIT_MS;
        ota_dl_action_t retry = ota_dl_poll(now);
        assert(retry.request && retry.id == a.id && retry.chunk == 0);
    }
    assert(!strcmp(ota_dl_poll(now + OTA_DL_WAIT_MS).status, "chunk_timeout"));
    assert(!ota_dl_poll(now + 2*OTA_DL_WAIT_MS).request);
    ota_dl_subscriptions(10,11,12);
    assert(!ota_dl_assign(&t, now).request);
    assert(!strcmp(ota_dl_poll(now+OTA_DL_WAIT_MS).status,"subscription_timeout"));
    ota_dl_refresh(now);
    assert(!strcmp(ota_dl_poll(now+2*OTA_DL_WAIT_MS).status,"metadata_timeout"));
    ota_dl_disconnect();
    s_ota_ready = tb = false;
    puts("PASS OTA-02 bounded retries, timer wrap, subscription and metadata timeouts");
    puts("PASS OTA-06 hash-only milestones, short tail and empty terminator");
}
#endif
