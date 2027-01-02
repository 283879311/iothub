/* make -C tests/uart_config run. Linux C11, pthreads, Python 3, managed cJSON.
 * Real config, v1 dispatch, UART initialization and status with mocked driver,
 * storage, publisher, reboot task and unrelated domains. No I/O or reboot.
 * Exit zero + PASS required. Only writes local build products. */
#define TEST_MQTT_CAS 1
#include "host_fixture.h"

static unsigned route_updates;
static uint32_t uart_route;
void data_pipe_apply_routes(uint32_t a, uint32_t b, uint32_t c)
{
    assert(a == stored.data_route_uart1 && b == stored.data_route_ble && c == stored.data_route_mqtt);
    route_updates++;
    uart_route = a;
}

SemaphoreHandle_t xSemaphoreCreateRecursiveMutexStatic(StaticSemaphore_t *buf) { return buf; }
int xSemaphoreTakeRecursive(SemaphoreHandle_t m, TickType_t ticks) { (void)m; (void)ticks; return 1; }
int xSemaphoreGiveRecursive(SemaphoreHandle_t m) { (void)m; return 1; }
TickType_t xTaskGetTickCount(void) { return 0; }
void vTaskDelay(TickType_t ticks) { (void)ticks; }
BaseType_t xTaskCreate(TaskFunction_t fn, const char *name, uint32_t stack, void *arg,
                       UBaseType_t prio, TaskHandle_t *out)
{
    assert(fn && !strcmp(name, "uart1_rx") && stack && !arg && prio && out);
    readers++;
    *out = &readers;
    return pdPASS;
}

int uart_read_bytes(int p, void *buf, uint32_t n, uint32_t ticks)
{ (void)p; (void)buf; (void)n; (void)ticks; abort(); }
esp_err_t uart_get_buffered_data_len(int p, size_t *n)
{ assert(p == UART_PORT); *n = 0; return ESP_OK; }
void data_pipe_set_uart_busy_ms(uint32_t ms) { assert(ms); }
void data_pipe_set_uart_rx_cutover(void (*cutover)(void)) { assert(cutover); }
data_pipe_input_t data_pipe_input_snapshot(data_port_t p)
{ assert(p == DATA_PORT_UART1); return (data_pipe_input_t){0}; }
bool data_pipe_feed_at(data_port_t p, const uint8_t *data, size_t n, data_pipe_input_t input)
{ (void)p; (void)data; (void)n; (void)input; abort(); }

static void rpc(const char *patch, bool tb, const char *error, bool reboot)
{
    char body[512];
    snprintf(body, sizeof(body), "{\"id\":7,\"version\":\"1.0\",\"cmd\":\"config.set\","
             "\"args\":{\"patch\":%s}}", patch);
    s_reboot_pending = false;
    published = false;
    unsigned previous = reboots;
    app_mqtt_apply_command(tb ? APP_MQTT_TB_RPC_PREFIX "31" : APP_MQTT_CUSTOM_RPC, body, strlen(body));
    assert(published && reply && cJSON_GetNumberValue(GET(reply, "id")) == 7);
    assert(!strcmp(reply_topic, tb ? "v1/devices/me/rpc/response/31" : APP_MQTT_CUSTOM_RPC "/resp"));
    assert(reboots == previous + reboot);
    if (error) {
        assert(cJSON_IsFalse(GET(reply, "ok")));
        assert(!strcmp(cJSON_GetStringValue(GET(GET(reply, "error"), "code")), error));
    } else {
        cJSON *data = GET(reply, "data");
        assert(cJSON_IsTrue(GET(reply, "ok")) && cJSON_IsTrue(GET(data, "saved")));
        assert(cJSON_IsTrue(GET(data, "applied")) == !reboot);
        assert(cJSON_IsTrue(GET(data, "restart_required")) == reboot);
        assert(!strcmp(cJSON_GetStringValue(GET(data, "effect")), reboot ? "reboot" : "none"));
    }
    cJSON_Delete(reply);
    reply = NULL;
}

static void check_runtime(int saved, int active, const char *frame)
{
    cJSON *r = app_cmd_build_uart_runtime();
    assert(r && cJSON_GetNumberValue(GET(r, "baudrate")) == saved);
    cJSON *a = GET(r, "active");
    if (frame) {
        assert(cJSON_GetNumberValue(GET(a, "baudrate")) == active);
        assert(!strcmp(cJSON_GetStringValue(GET(a, "frame")), frame));
    } else {
        assert(cJSON_IsNull(a));
    }
    cJSON_Delete(r);
}

static void ble_patch(int rate, const char *parity)
{
    char body[180];
    snprintf(body, sizeof(body), "{\"patch\":{\"uart_baudrate\":%d,\"uart_parity_mode\":\"%s\"}}", rate, parity);
    cJSON *args = cJSON_Parse(body), *result = NULL;
    app_cmd_result_t out;
    const char *err = NULL;
    app_cmd_context_t ctx = app_cmd_ctx_entry(APP_CMD_SOURCE_BLE);
    ctx.auth_level = APP_CMD_AUTH_LOCAL_TOKEN;
    assert(app_cmd_v1_execute(&ctx, "config.set", args, &result, &out, &err));
    assert(out.reboot_after_response && cJSON_IsTrue(GET(result, "restart_required")));
    cJSON_Delete(result);
    cJSON_Delete(args);
}

static void test_validation(void)
{
    unsigned before = saves;
    const char *bad[] = {
        "{\"uart_baudrate\":0}", "{\"uart_baudrate\":4000001}",
        "{\"uart_baudrate\":9600.5}", "{\"uart_baudrate\":\"-1\"}",
        "{\"uart_data_bits\":9}", "{\"uart_data_bits\":4}", "{\"uart_data_bits\":7.25}",
        "{\"uart_stop_bits\":1.5}", "{\"uart_stop_bits\":0}", "{\"uart_stop_bits\":3}",
        "{\"uart_parity_mode\":1}", "{\"uart_parity_mode\":\"wrong\"}",
        "{\"uart_parity_mode\":false}", "{\"uart_baudrate\":19200,\"uart_stop_bits\":3}"
    };
    for (size_t i = 0; i < sizeof(bad)/sizeof(*bad); i++) {
        rpc(bad[i], i % 2, "invalid_argument", false);
    }
    rpc("{\"uart_baudrate\":38400,\"mqtt_port\":1883}", false, "forbidden", false);
    rpc("{\"uart_baudrate\":38400,\"bt_role\":1}", true, "forbidden", false);
    app_cmd_cfg_txn_t txn;
    assert(app_cmd_cfg_txn_begin(&txn));
    rpc("{\"uart_baudrate\":38400}", true, "busy", false);
    assert(app_cmd_cfg_txn_end(txn));
    fail_save = true;
    rpc("{\"uart_baudrate\":19200}", false, "storage_failed", false);
    fail_save = false;
    assert(saves == before && s_config.uart_baudrate == 115200 && stored.uart_baudrate == 115200);
    check_runtime(115200, 115200, "8E1");
}

static void test_restore(void)
{
    rpc("{\"uart_baudrate\":\"38400\",\"uart_data_bits\":7,\"uart_parity_mode\":3,\"uart_stop_bits\":2}",
        false, NULL, true);
    check_runtime(38400, 115200, "8E1");
    cJSON *root = cJSON_CreateObject();
    assert(app_cmd_add_uart_config(root, &stored));
    cJSON *uart = GET(root, "uart");
    assert(!strcmp(cJSON_GetStringValue(GET(uart, "uart_parity_mode")), "odd"));
    assert(cJSON_GetNumberValue(GET(uart, "uart_data_bits")) == 7);
    assert(cJSON_GetNumberValue(GET(uart, "uart_stop_bits")) == 2);
    assert(cJSON_GetNumberValue(GET(uart, "uart_baudrate")) == 38400);
    char *patch = cJSON_PrintUnformatted(uart);
    unsigned before = saves;
    rpc(patch, true, NULL, false);
    assert(saves == before);
    cJSON_free(patch);
    cJSON_Delete(root);
    s_config = stored;
    assert(app_uart_apply_config() == ESP_OK);
    assert(hw.stop_bits == UART_STOP_BITS_2 && hw.data_bits == UART_DATA_7_BITS);
    check_runtime(38400, 38400, "7O2");
    fail_read = true;
    check_runtime(38400, 0, NULL);
    fail_read = false;
    rpc("{\"uart_baudrate\":2400}", true, NULL, true);
    fail_install = true;
    assert(app_uart_apply_config() == ESP_FAIL);
    check_runtime(2400, 0, NULL);
    fail_install = false;
    assert(app_uart_apply_config() == ESP_OK && hw.source_clk == UART_SCLK_REF_TICK);
    check_runtime(2400, 2400, "7O2");
    assert(readers == 1);
}

static void test_routes(void)
{
    assert(route_updates == 0);
    rpc("{\"data_route_uart1\":6,\"uart_data_bits\":4}", false, "invalid_argument", false);
    assert(route_updates == 0);
    rpc("{\"data_route_uart1\":6,\"uart_data_bits\":8}", true, NULL, true);
    assert(route_updates == 1 && uart_route == 6 && stored.uart_data_bits == 8);
    check_runtime(2400, 2400, "7O2");
    assert(app_uart_apply_config() == ESP_OK);
    check_runtime(2400, 2400, "8O2");
    rpc("{\"data_route_uart1\":2}", false, NULL, false);
    assert(route_updates == 2 && uart_route == 2 && readers == 1);
}

static pthread_barrier_t start;
static void *change_config(void *arg)
{
    bool ble = arg != NULL;
    app_cmd_context_t ctx = app_cmd_ctx_entry(ble ? APP_CMD_SOURCE_BLE : APP_CMD_SOURCE_MQTT);
    ctx.auth_level = APP_CMD_AUTH_LOCAL_TOKEN;
    cJSON *args = cJSON_Parse(ble ?
        "{\"patch\":{\"uart_baudrate\":9600,\"uart_data_bits\":8,\"uart_parity_mode\":0}}" :
        "{\"patch\":{\"uart_baudrate\":19200,\"uart_data_bits\":7,\"uart_parity_mode\":2}}");
    const char *err = NULL;
    cJSON *res = NULL;
    app_cmd_result_t out;
    pthread_barrier_wait(&start);
    assert(app_cmd_v1_execute(&ctx, "config.set", args, &res, &out, &err));
    assert(out.reboot_after_response && cJSON_IsTrue(GET(res, "saved")));
    cJSON_Delete(args);
    cJSON_Delete(res);
    published = true;
    pthread_barrier_wait(&start);
    app_reboot_schedule(ble ? "ble_cmd_reboot" : "mqtt_cmd_reboot");
    return NULL;
}

static void test_concurrent(void)
{
    assert(!pthread_barrier_init(&start, NULL, 2));
    for (int i = 0; i < 100; ++i) {
        unsigned old_reboots = reboots;
        unsigned old_saves = saves;
        s_reboot_pending = false;
        s_config.uart_baudrate = 38400;
        pthread_t a, b;
        assert(!pthread_create(&a, NULL, change_config, &i));
        assert(!pthread_create(&b, NULL, change_config, NULL));
        assert(!pthread_join(a, NULL) && !pthread_join(b, NULL));
        assert(saves == old_saves + 2 && reboots == old_reboots + 1);
        assert((stored.uart_baudrate == 9600 && stored.uart_data_bits == 8 && stored.uart_parity_mode == 0) ||
               (stored.uart_baudrate == 19200 && stored.uart_data_bits == 7 && stored.uart_parity_mode == 2));
        assert(!memcmp(&stored, &s_config, sizeof(stored)));
    }
    assert(!pthread_barrier_destroy(&start));
}

static void test_saved_open(void)
{
    strcpy(s_config.sta_ssid, "A");
    strcpy(s_config.sta_password, "private-test");
    s_config.net_mode = NET_MODE_STA;
    cJSON *patch = cJSON_Parse("{\"sta_ssid\":\"Guest\",\"sta_password_clear\":true}");
    assert(patch);
    /* A public patch cannot opt in to the verified open-network exception. */
    assert(config_apply_patch(patch, NULL, NULL) == ESP_ERR_INVALID_ARG);
    fail_save = true;
    assert(config_apply_verified_open_profile(patch, NULL, NULL) != ESP_OK);
    assert(!strcmp(s_config.sta_ssid,"A") && !strcmp(s_config.sta_password,"private-test"));
    fail_save = false;
    assert(config_apply_verified_open_profile(patch, NULL, NULL) == ESP_OK);
    assert(!strcmp(stored.sta_ssid,"Guest") && !stored.sta_password[0]);
    assert(!strcmp(s_config.sta_ssid,stored.sta_ssid) && !s_config.sta_password[0]);
    cJSON_Delete(patch);
    puts("PASS profile open commit, failed save and config.set isolation");
}

#include "test_cas.h"

int main(void)
{
    pthread_mutexattr_t attr;
    assert(!pthread_mutexattr_init(&attr));
    assert(!pthread_mutexattr_settype(&attr, PTHREAD_MUTEX_RECURSIVE));
    assert(!pthread_mutex_init(&lock, &attr));
    assert(!pthread_mutexattr_destroy(&attr));
    app_uart_init();
    s_config.uart_baudrate = 115200;
    s_config.uart_data_bits = 8;
    s_config.uart_stop_bits = 1;
    assert(app_uart_apply_config() == ESP_OK);
    check_runtime(115200, 115200, "8N1");
    rpc("{\"uart_baudrate\":9600,\"uart_data_bits\":8,\"uart_stop_bits\":1,\"uart_parity_mode\":\"none\"}", true, NULL, true);
    assert(installs == 1 && saves == 1);
    check_runtime(9600, 115200, "8N1");
    assert(app_uart_apply_config() == ESP_OK);
    check_runtime(9600, 9600, "8N1");
    rpc("{\"uart_baudrate\":9600,\"uart_parity_mode\":0}", false, NULL, false);
    assert(saves == 1);
    ble_patch(115200, "even");
    assert(app_uart_apply_config() == ESP_OK);
    check_runtime(115200, 115200, "8E1");
    assert(readers == 1);
    test_validation();
    test_restore();
    test_routes();
    test_concurrent();
    test_saved_open();
    test_mqtt_cas();
    puts("PASS DP-04 BLE, TB/custom RPC, persistence, runtime, invalid patches and 100 concurrent pairs");
}
