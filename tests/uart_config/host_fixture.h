#pragma once
/* Shared in-memory config, mock UART driver setup, v1 handlers and RPC capture.
 * Each test supplies its own task runner, byte I/O and routing implementation. */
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
int64_t esp_timer_get_time(void) { static atomic_uint t; return (int64_t)++t * 1000000; }
void app_config_lock(void) { assert(!pthread_mutex_lock(&lock)); }
void app_config_unlock(void) { assert(!pthread_mutex_unlock(&lock)); }
#ifdef TEST_MQTT_CAS
#include "cas_nvs.h"
#else
esp_err_t app_config_save(app_config_t *cfg)
{
    if (fail_save) return ESP_FAIL;
    stored = *cfg;
    saves++;
    return ESP_OK;
}
#endif
void app_copy_string(char *out, size_t n, const char *s) { snprintf(out, n, "%s", s); }
void app_io_get_state(app_io_state_t *io) { memset(io, 0, sizeof(*io)); }
const char *app_io_source_name(app_io_source_t source) { (void)source; return "mock"; }
void app_io_apply_policies_at_runtime(void) { abort(); }
#ifdef TEST_MQTT_CAS
static atomic_uint mqtt_restarts;
bool app_mqtt_schedule_restart_forced(void) { ++mqtt_restarts; return true; }
void app_mqtt_clear_fatal(void) {}
#else
bool app_mqtt_schedule_restart_forced(void) { abort(); }
void app_mqtt_clear_fatal(void) { abort(); }
#endif
uint8_t app_network_mode_from_string(const char *s) { (void)s; abort(); }
static void app_cmd_save_profile_from_params(const cJSON *p) { (void)p; }

#define UNRELATED(name) bool name(const app_cmd_context_t *ctx, const cJSON *p, \
    cJSON **resp, const char **err) { (void)ctx; (void)p; (void)resp; (void)err; abort(); }
bool app_cmd_net_tryconnect_adapter(const app_cmd_context_t *ctx, const cJSON *p,
                                    bool saved, cJSON **resp, const char **err)
{
    (void)ctx; (void)p; (void)saved; (void)resp; (void)err; abort();
}
UNRELATED(app_cmd_net_apply_adapter)
UNRELATED(app_cmd_net_cancel_adapter)

gpio_num_t app_uart_rx_gpio(void) { return UART_RX_GPIO; }
gpio_num_t app_uart_tx_gpio(void) { return UART_TX_GPIO; }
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
