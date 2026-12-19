/* make -C tests/uart_config run. Linux C11, pthreads, Python 3, managed cJSON.
 * Real config, v1 dispatch, UART initialization and status with mocked driver,
 * storage, publisher, reboot task and unrelated domains. No I/O or reboot.
 * Exit zero + PASS required. Only writes local build products. */
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cmd_cfg_txn.h"
#include "cmd_error.h"
#include "cmd_net_adapter.h"
#include "cmd_uart.h"
#include "cmd_v1.h"
#include "config_apply.h"
#include "data_pipe.h"
#include "esp_log.h"
#include "freertos/task.h"
#include "mqtt_rx.h"
#include "state.h"
#include "uart.h"
#include "uart_internal.h"

static const char *TAG = "dp04";
static pthread_mutex_t lock;
app_config_t s_config;
static app_config_t stored;
static uart_config_t hw;
static bool fail_save, fail_read, fail_install;
static unsigned saves, installs, readers;
static atomic_uint reboots;
static _Thread_local bool published;
static _Thread_local cJSON *reply;
static _Thread_local char reply_topic[128];
static int64_t s_last_cmd_ms;

void host_log_sink(const char *tag, const char *fmt, ...) { (void)tag; (void)fmt; }
const char *esp_err_to_name(esp_err_t e) { (void)e; return "mock"; }
int64_t esp_timer_get_time(void) { static int64_t t; return t += 1000000; }
void app_config_lock(void) { assert(!pthread_mutex_lock(&lock)); }
void app_config_unlock(void) { assert(!pthread_mutex_unlock(&lock)); }
esp_err_t app_config_save(const app_config_t *cfg)
{
    if (fail_save) return ESP_FAIL;
    stored = *cfg;
    saves++;
    return ESP_OK;
}
void app_copy_string(char *out, size_t n, const char *s) { snprintf(out, n, "%s", s); }
void app_io_get_state(app_io_state_t *io) { memset(io, 0, sizeof(*io)); }
const char *app_io_source_name(app_io_source_t source) { (void)source; return "mock"; }
void app_io_apply_policies_at_runtime(void) { abort(); }
bool app_mqtt_schedule_restart_forced(void) { abort(); }
void app_mqtt_clear_fatal(void) { abort(); }
uint8_t app_network_mode_from_string(const char *s) { (void)s; abort(); }
static unsigned route_updates;
static uint32_t uart_route;
void data_pipe_apply_routes(uint32_t a, uint32_t b, uint32_t c)
{
    assert(a == stored.data_route_uart1 && b == stored.data_route_ble && c == stored.data_route_mqtt);
    route_updates++;
    uart_route = a;
}
static void app_cmd_save_profile_from_params(const cJSON *p) { (void)p; }

#define UNRELATED(name) bool name(const app_cmd_context_t *ctx, const cJSON *p, \
    cJSON **resp, const char **err) { (void)ctx; (void)p; (void)resp; (void)err; abort(); }
UNRELATED(app_cmd_net_tryconnect_adapter)
UNRELATED(app_cmd_net_apply_adapter)
UNRELATED(app_cmd_net_cancel_adapter)

gpio_num_t app_uart_rx_gpio(void) { return UART_RX_GPIO; }
gpio_num_t app_uart_tx_gpio(void) { return UART_TX_GPIO; }
SemaphoreHandle_t xSemaphoreCreateRecursiveMutexStatic(StaticSemaphore_t *buf) { return buf; }
int xSemaphoreTakeRecursive(SemaphoreHandle_t m, TickType_t ticks) { (void)m; (void)ticks; return 1; }
int xSemaphoreGiveRecursive(SemaphoreHandle_t m) { (void)m; return 1; }
void vTaskDelay(TickType_t ticks) { (void)ticks; }
BaseType_t xTaskCreate(TaskFunction_t fn, const char *name, uint32_t stack, void *arg,
                       UBaseType_t prio, TaskHandle_t *out)
{
    assert(fn && !strcmp(name, "uart1_rx") && stack && !arg && prio && out);
    readers++;
    *out = &readers;
    return pdPASS;
}
esp_err_t uart_param_config(int p, const uart_config_t *cfg)
{
    assert(p == UART_PORT);
    hw = *cfg;
    return ESP_OK;
}
esp_err_t uart_driver_delete(int p) { assert(p == UART_PORT); return ESP_OK; }
esp_err_t uart_driver_install(int p, int rx, int tx, int n, void *q, int flags)
{
    assert(p == UART_PORT && rx && tx && !n && !q && flags);
    installs++;
    return fail_install ? ESP_FAIL : ESP_OK;
}
esp_err_t uart_set_pin(int p, int tx, int rx, int rts, int cts)
{
    assert(p == UART_PORT && tx == UART_TX_GPIO && rx == UART_RX_GPIO && rts == cts);
    return ESP_OK;
}
esp_err_t uart_flush_input(int p) { assert(p == UART_PORT); return ESP_OK; }
int uart_read_bytes(int p, void *buf, uint32_t n, uint32_t ticks)
{ (void)p; (void)buf; (void)n; (void)ticks; abort(); }
bool data_pipe_feed(data_port_t p, const uint8_t *data, size_t n)
{ (void)p; (void)data; (void)n; abort(); }
#define GETTER(name, type, field) esp_err_t name(int p, type *v) \
    { assert(p == UART_PORT); *v = hw.field; return fail_read ? ESP_FAIL : ESP_OK; }
GETTER(uart_get_baudrate, uint32_t, baud_rate)
GETTER(uart_get_word_length, uart_word_length_t, data_bits)
GETTER(uart_get_stop_bits, uart_stop_bits_t, stop_bits)
GETTER(uart_get_parity, uart_parity_t, parity)

static void app_mqtt_publish_command_response(const char *topic, cJSON *resp)
{
    assert(!reply);
    /* Numeric v1 ids are Raw until serialization. Inspect the wire form. */
    char *body = cJSON_PrintUnformatted(resp);
    assert(body);
    reply = cJSON_Parse(body);
    cJSON_free(body);
    snprintf(reply_topic, sizeof(reply_topic), "%s", topic);
    published = true;
}
static void record_restart(const char *name)
{
    assert(published && name);
    atomic_fetch_add(&reboots, 1);
}
#define xTaskCreateStatic(fn, name, ...) record_restart(name)
#include "paths.inc"

#define GET(obj, key) cJSON_GetObjectItemCaseSensitive(obj, key)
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
    puts("PASS DP-04 BLE, TB/custom RPC, persistence, runtime, invalid patches and 100 concurrent pairs");
}
