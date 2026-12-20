/* Linux C11 / pthread / cJSON. make -C tests/data_pipe routes.
 * Exercise the real configuration transaction and JSON readback with an
 * in-memory NVS stand-in. No device, radio, flash, command transport or driver.
 * Local build only. Exit 0 plus PASS on stdout required. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "freertos/task.h"
#include "cmd_data_routes.h"
#include "cmd_error.h"
#include "config_apply.h"
#include "data_pipe.h"
#include "mem_guard.h"
#include "uart.h"

app_config_t s_config;
static app_config_t saved;
static unsigned saves;
static bool fail_save;
static pthread_mutex_t config_lock = PTHREAD_MUTEX_INITIALIZER;
void app_config_lock(void) { pthread_mutex_lock(&config_lock); }
void app_config_unlock(void) { pthread_mutex_unlock(&config_lock); }
esp_err_t app_config_save(const app_config_t *cfg)
{
    if (fail_save) return ESP_FAIL;
    saved = *cfg;
    saves++;
    return ESP_OK;
}

void host_log_sink(const char *tag, const char *fmt, ...) { (void)tag; (void)fmt; }
const char *esp_err_to_name(esp_err_t err) { (void)err; return "mock"; }
void app_copy_string(char *dst, size_t n, const char *s) { snprintf(dst, n, "%s", s); }
void app_io_apply_policies_at_runtime(void) { abort(); }
void app_mqtt_clear_fatal(void) { abort(); }
bool app_mqtt_schedule_restart_forced(void) { abort(); }
uint8_t app_network_mode_from_string(const char *mode) { (void)mode; abort(); }
app_mem_level_t app_mem_level(void) { abort(); }
TickType_t xTaskGetTickCount(void) { return 0; }
void vTaskDelay(TickType_t ticks) { (void)ticks; abort(); }
void xTaskNotifyGive(TaskHandle_t handle) { (void)handle; abort(); }
uint32_t ulTaskNotifyTake(BaseType_t c, TickType_t w) { (void)c; (void)w; abort(); }
BaseType_t xTaskCreate(TaskFunction_t fn, const char *name, uint32_t stack,
                       void *arg, UBaseType_t prio, TaskHandle_t *out)
{
    (void)fn; (void)name; (void)stack; (void)arg; (void)prio; (void)out;
    abort();
}

static unsigned driver_calls;
static bool switch_during_wait;
esp_err_t app_uart_send_data(const char *encoding, const char *data, unsigned *sent)
{
    assert(!strcmp(encoding, "text"));
    if (switch_during_wait) {
        data_pipe_apply_routes(4, 0, 1);
        return ESP_ERR_NOT_ALLOWED;
    }
    driver_calls++;
    *sent = strlen(data);
    return ESP_OK;
}

static void test_commands(void)
{
    app_cmd_context_t ble = {.source = APP_CMD_SOURCE_BLE, .channel_epoch = data_pipe_ble_session()};
    app_cmd_context_t mqtt = {.source = APP_CMD_SOURCE_MQTT};
    cJSON *args = cJSON_Parse("{\"data\":\"abc\",\"enabled\":true}");
    cJSON *result = NULL;
    assert(!strcmp(app_cmd_uart_send(&mqtt, args, &result), "guard_rejected"));
    assert(!strcmp(app_cmd_data_loopback(&mqtt, args, &result), "guard_rejected"));
    data_pipe_apply_routes(6, 4, 3);
    const char *err = app_cmd_uart_send(&ble, args, &result);
    assert(err && !strcmp(app_cmd_v1_error_code(err), "guard_rejected"));
    assert(!driver_calls && !result);
    assert(!app_cmd_data_loopback(&ble, args, &result));
    assert(cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(result, "loopback")));
    cJSON_Delete(result);
    result = NULL;
    assert(app_cmd_uart_send(&ble, args, &result) && !driver_calls);
    data_pipe_ble_disconnected();
    assert(app_cmd_data_loopback(&ble, args, &result) && !data_pipe_loopback());
    ble.channel_epoch = data_pipe_ble_session();
    data_pipe_apply_routes(6, 5, 3);
    assert(!app_cmd_uart_send(&ble, args, &result));
    assert(driver_calls == 1 && cJSON_GetNumberValue(cJSON_GetObjectItemCaseSensitive(result, "sent")) == 3);
    cJSON_Delete(result);
    result = NULL;
    switch_during_wait = true;
    err = app_cmd_uart_send(&ble, args, &result);
    assert(err && !strcmp(app_cmd_v1_error_code(err), "guard_rejected") && driver_calls == 1);
    cJSON_Delete(args);
}

static void check(const unsigned uart, const unsigned ble, const unsigned mqtt, bool loopback)
{
    const unsigned expected[] = {uart, ble, mqtt};
    const char *keys[] = {"data_route_uart1", "data_route_ble", "data_route_mqtt"};
    cJSON *root = cJSON_CreateObject();
    assert(root && app_cmd_add_datapipe(root));
    cJSON *dp = cJSON_GetObjectItemCaseSensitive(root, "datapipe");
    cJSON *stored = cJSON_GetObjectItemCaseSensitive(dp, "saved");
    cJSON *active = cJSON_GetObjectItemCaseSensitive(dp, "effective");
    for (unsigned i = 0; i < 3; ++i) {
        assert(cJSON_GetNumberValue(cJSON_GetObjectItemCaseSensitive(stored, keys[i])) == expected[i]);
        assert(cJSON_GetNumberValue(cJSON_GetObjectItemCaseSensitive(active, keys[i])) ==
               (loopback ? 1u << i : expected[i]));
    }
    cJSON *flag = cJSON_GetObjectItemCaseSensitive(dp, "loopback");
    cJSON *exclusive = cJSON_GetObjectItemCaseSensitive(dp, "mqtt_exclusive");
    assert(cJSON_IsBool(flag) && cJSON_IsTrue(flag) == loopback);
    assert(cJSON_IsBool(exclusive) && cJSON_IsTrue(exclusive) == ((mqtt & 1) && !(ble & 1)));
    cJSON_Delete(root);
}

int main(void)
{
    cfg_effect_t effect;
    cJSON *changes = NULL;
    const char *initial = "{\"data_route_uart1\":2,\"data_route_ble\":5,\"data_route_mqtt\":2}";
    assert(config_apply_json(initial, &changes, &effect) == ESP_OK);
    assert(cJSON_GetArraySize(changes) == 3 && saves == 1 && effect == CFG_EFFECT_NONE);
    cJSON_Delete(changes);
    check(2, 5, 2, false);
    assert(config_apply_json(initial, NULL, NULL) == ESP_OK && saves == 1);
    assert(config_apply_json("{\"data_route_ble\":0,\"data_route_mqtt\":8}", NULL, NULL)
           == ESP_ERR_INVALID_ARG);
    assert(config_apply_json("{\"data_route_uart1\":1.5}", NULL, NULL) == ESP_ERR_INVALID_ARG);
    assert(saves == 1);
    check(2, 5, 2, false);
    fail_save = true;
    assert(config_apply_json("{\"data_route_uart1\":6}", NULL, NULL) == ESP_FAIL);
    assert(s_config.data_route_uart1 == 2 && saved.data_route_uart1 == 2 && saves == 1);
    check(2, 5, 2, false);
    fail_save = false;
    data_pipe_set_loopback(true);
    assert(config_apply_json("{\"data_route_ble\":4,\"data_route_mqtt\":3}", NULL, NULL) == ESP_OK);
    check(2, 4, 3, true);
    assert(!data_pipe_uart_command_allowed());
    data_pipe_ble_disconnected();
    check(2, 4, 3, false);
    assert(!data_pipe_uart_command_allowed());
    data_pipe_apply_routes(0, 0, 0);
    s_config = saved;
    assert(config_apply_domain_apply(CFG_DOMAIN_DATAPIPE) == ESP_OK);
    check(2, 4, 3, false);
    assert(config_apply_json("{\"data_route_ble\":5}", NULL, NULL) == ESP_OK);
    check(2, 5, 3, false);
    assert(data_pipe_uart_command_allowed());
    assert(!strcmp(app_cmd_v1_error_code("uart_mqtt_exclusive"), "guard_rejected"));
    assert(!strcmp(app_cmd_v1_error_code("guard_rejected"), "forbidden"));
    test_commands();
    puts("PASS route patch, rollback, readback, restore, exclusivity and wire error");
    return 0;
}
