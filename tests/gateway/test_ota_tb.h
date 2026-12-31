#pragma once

#define SHA_SAMPLE "0123456789abcdef0123456789ABCDEF0123456789abcdef0123456789abcdef"
static const char assignment[] =
    "{\"shared\":{\"fw_title\":\"iothub-esp32\",\"fw_version\":\"1.3.1\","
    "\"fw_size\":1189040,\"fw_checksum_algorithm\":\"SHA256\","
    "\"fw_checksum\":\"" SHA_SAMPLE "\",\"data\":\"QUJD\",\"app_api_port\":42}}";

static void check_ota_field(const char *name, const char *value, app_ota_tb_result_t expected)
{
    cJSON *root = cJSON_Parse(assignment);
    cJSON *fields = GET(root, "shared");
    cJSON_DeleteItemFromObjectCaseSensitive(fields, name);
    if (value) assert(cJSON_AddItemToObject(fields, name, cJSON_Parse(value)));
    app_ota_tb_target_t target;
    assert(app_ota_tb_parse(root, "1.3.0", 0x1e0000, &target) == expected);
    if (expected != OTA_TB_CURRENT && expected != OTA_TB_DIFFERENT)
        assert(!target.version[0] && !target.sha256[0] && !target.size);
    cJSON_Delete(root);
}

/* The Host clock advances one second per read. Keep MQTT connected without
 * any PUBACK callbacks or live attributes to reproduce the initial stall. */
static void ota_wait_snapshot(void)
{
    for (int i = 0; i < 21; ++i) ota_tick();
}

static void ota_initial_suback(void)
{
    ota_dl_subscriptions(62, 63, 64);
    s_cloud_subscription = 61;
    app_mqtt_attributes_subscribed(s_mqtt.client, 61, "\1", 1);
}

static void test_ota_initial_query(void)
{
    char old[56], latest[56];
    unsigned chunks = chunk_requests, samples = rx_samples;
    ota_queries = ota_reports = 0;
    ota_initial_suback();
    uint32_t first = s_ota_request, binding = s_cloud_request;
    assert(first && s_cloud_pending && ota_queries == 1);
    snprintf(old, sizeof(old), APP_MQTT_BINDING_RESPONSE "%u", (unsigned)first);
    for (int i = 0; i < 10; ++i) ota_tick();
    assert(ota_queries == 1);
    ota_wait_snapshot();
    assert(ota_queries == 2 && s_ota_request && s_ota_request != first);
    assert(s_cloud_pending && s_cloud_request == binding && rx_samples == samples);
    snprintf(latest, sizeof(latest), APP_MQTT_BINDING_RESPONSE "%u", (unsigned)s_ota_request);
    publish(old, assignment, strlen(assignment));
    assert(!ota_reports && s_ota_request);
    publish(latest, "{}", 2);
    ota_wait_snapshot();
    assert(ota_reports == 1 && strstr(ota_report, "unassigned") && ota_queries == 2);

    reject_ota_enqueue = true;
    ota_initial_suback();
    assert(!s_ota_request && ota_queries == 3);
    reject_ota_enqueue = false;
    ota_wait_snapshot();
    assert(s_ota_request && ota_queries == 4);
    snprintf(latest, sizeof(latest), APP_MQTT_BINDING_RESPONSE "%u", (unsigned)s_ota_request);
    publish(latest, "{}", 2);
    assert(ota_reports == 2 && !s_ota_request);

    samples = rx_samples;
    ota_initial_suback();
    ota_wait_snapshot();
    first = s_ota_request;
    ota_wait_snapshot();
    assert(first && s_ota_request && first != s_ota_request && ota_queries == 7);
    assert(rx_samples == samples);
    ota_wait_snapshot();
    ota_wait_snapshot();
    assert(ota_queries == 7 && !s_ota_request && rx_samples == samples + 1);
    assert(strstr(rx_report, "metadata_timeout"));

    /* A live change takes ownership. No retry of the superseded snapshot. */
    ota_initial_suback();
    const char *delta = "{\"fw_version\":\"1.3.1\"}";
    publish("v1/devices/me/attributes", delta, strlen(delta));
    ota_wait_snapshot();
    assert(ota_queries == 9 && !s_ota_request && rx_samples == samples + 2);
    ota_initial_suback();
    ota_reset_query_locked();
    ota_dl_disconnect();
    ota_wait_snapshot();
    assert(ota_queries == 10 && !s_ota_request && chunk_requests == chunks);
    puts("PASS OTA-08 initial metadata loss, enqueue rejection, retry limit and supersession");
}

static void test_ota_tb(void)
{
    cJSON *current = cJSON_CreateObject();
    assert(app_ota_tb_add_current(current, "1.3.0"));
    assert(!strcmp(cJSON_GetStringValue(GET(current, "current_fw_title")), "iothub-esp32"));
    assert(!strcmp(cJSON_GetStringValue(GET(current, "current_fw_version")), "1.3.0"));
    assert(!GET(current, "fw_state"));
    cJSON_Delete(current);
    app_ota_tb_target_t target;
    cJSON *empty = cJSON_CreateObject();
    assert(app_ota_tb_parse(empty, "1.3.0", 0x1e0000, &target) == OTA_TB_UNASSIGNED);
    cJSON_Delete(empty);
    assert(app_ota_tb_parse(NULL, "1.3.0", 0x1e0000, &target) == OTA_TB_INVALID);
    cJSON *package = cJSON_Parse(assignment);
    assert(app_ota_tb_parse(package, "1.3.0", 0x1e0000, &target) == OTA_TB_DIFFERENT);
    assert(!strcmp(target.sha256, SHA_SAMPLE) && target.size == 1189040);
    cJSON_Delete(package);


    check_ota_field("fw_version", "\"1.3.0\"", OTA_TB_CURRENT);
    check_ota_field("fw_version", "\"1.3-unknown\"", OTA_TB_INVALID);
    check_ota_field("fw_version", "\"01.3.1\"", OTA_TB_INVALID);
    check_ota_field("fw_version", NULL, OTA_TB_INVALID);
    check_ota_field("fw_title", "\"another-board\"", OTA_TB_WRONG_PRODUCT);
    check_ota_field("fw_size", "1966081", OTA_TB_SIZE_ERROR);
    check_ota_field("fw_size", "1966080", OTA_TB_DIFFERENT);
    check_ota_field("fw_size", "1.5", OTA_TB_SIZE_ERROR);
    check_ota_field("fw_size", "0", OTA_TB_SIZE_ERROR);
    check_ota_field("fw_checksum_algorithm", "\"MD5\"", OTA_TB_BAD_CHECKSUM);
    check_ota_field("fw_checksum_algorithm", "\"SHA-256\"", OTA_TB_DIFFERENT);
    check_ota_field("fw_checksum", "\"broken\"", OTA_TB_BAD_CHECKSUM);
    check_ota_field("fw_url", "\"https://example.invalid/image\"", OTA_TB_EXTERNAL_URL);

    tb = true;
    routes(0, 0, 3);
    clear_output();
    s_ota_ready = false;
    s_ota_request = 0;
    ota_queries = ota_reports = 0;
    s_cloud_subscription = 41;
    app_mqtt_attributes_subscribed(s_mqtt.client, 41, "\x80", 1);
    assert(!ota_queries && !s_ota_ready);
    s_cloud_subscription = 42;
    app_mqtt_attributes_subscribed(s_mqtt.client, 42, "\1", 1);
    assert(ota_queries == 1 && s_ota_request && s_cloud_pending && s_ota_request != s_cloud_request);
    uint32_t binding = s_cloud_request;
    char old[56], latest[56];
    snprintf(old, sizeof(old), APP_MQTT_BINDING_RESPONSE "%u", (unsigned)s_ota_request);
    const char *live = "v1/devices/me/attributes";
    const char *delta = "{\"fw_version\":\"1.3.1\"}";
    publish(live, delta, strlen(delta));
    assert(ota_queries == 2 && !ota_reports && s_cloud_request == binding);
    snprintf(latest, sizeof(latest), APP_MQTT_BINDING_RESPONSE "%u", (unsigned)s_ota_request);
    publish(old, assignment, strlen(assignment));
    event_t retained = {s_mqtt.client, latest, assignment, (int)strlen(latest),
                        (int)strlen(assignment), 0, (int)strlen(assignment), 9, true};
    app_mqtt_receive_data(&retained);
    assert(!ota_reports && s_ota_request);
    fragment(latest, assignment, 13, 0, strlen(assignment));
    fragment(NULL, assignment + 13, strlen(assignment)-13, 13, strlen(assignment));
    assert(!s_ota_request && ota_reports == 1 && s_cloud_pending);
    assert(strstr(ota_report, "\"different\"") && strstr(ota_report, "\"1.3.1\""));
    assert(strstr(ota_report, "1189040") && !strstr(ota_report, "fw_state"));
    assert(!strstr(ota_report, "app_api") && !strstr(ota_report, "QUJD"));
    publish(latest, assignment, strlen(assignment));
    assert(ota_reports == 1);
    drain();
    expect(UART, NULL, 0);
    expect(BLE, NULL, 0);

    reject_ota_enqueue = true;
    publish(live, delta, strlen(delta));
    assert(!s_ota_request && ota_queries == 3);
    reject_ota_enqueue = false;
    publish(live, delta, strlen(delta));
    snprintf(latest, sizeof(latest), APP_MQTT_BINDING_RESPONSE "%u", (unsigned)s_ota_request);
    const char *none = "{\"shared\":{}}";
    publish(latest, none, strlen(none));
    assert(ota_reports == 2 && strstr(ota_report, "\"unassigned\""));
    tb = false;
    publish(live, delta, strlen(delta));
    assert(ota_queries == 4 && ota_reports == 2);
    tb = true;
    test_ota_initial_query();
    tb = false;
    s_ota_ready = s_cloud_pending = false;
    puts("PASS OTA-01 TB identity, SUBACK, snapshot isolation, stale replies and metadata gates");
}
