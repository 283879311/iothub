#pragma once
#include "host_fixture.h"
#include <openssl/evp.h>
#include "bt_gatts.h"
#include "cmd_data_routes.h"
#include "common.h"
#include "config_cloud.h"
#include "mem_guard.h"
#include "mqtt_event.h"
#include "transport_ble.h"

#define UART DATA_PORT_UART1
#define BLE DATA_PORT_BLE
#define MQTT DATA_PORT_MQTT

typedef struct { size_t n; uint8_t buf[8192]; } stream_t;
static stream_t output[3];
static TaskFunction_t rx_task, pipe_task;
static pthread_mutex_t serial = PTHREAD_MUTEX_INITIALIZER;
static bool mqtt_lock_busy;
static size_t tx_space = 2048, tx_drain;
static bool paced_uart;
static unsigned tx_short, waits;
static int tx_write_result = 1; /* <= 0 injects a driver failure or zero progress. */
static void (*on_wait)(void);
static TickType_t ticks;
/* The reader's simulated 100 Hz clock must not consume the worker's TX budget. */
static _Thread_local bool serial_reader;
static _Thread_local TickType_t serial_now;
static void (*on_serial_tick)(void);
TickType_t xTaskGetTickCount(void) { return serial_reader ? serial_now : ticks; }
static const uint8_t *serial_bytes;
static size_t serial_left;
static void (*after_serial_unlock)(void);

static void capture(unsigned port, const void *data, size_t n)
{
    stream_t *s = &output[port];
    assert(n && s->n + n <= sizeof(s->buf));
    memcpy(s->buf + s->n, data, n);
    s->n += n;
}

/* Hold notifications across the worker's empty-check/wait boundary. */
static pthread_mutex_t wake_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t wake = PTHREAD_COND_INITIALIZER;
static bool run_worker;
static unsigned pending;
static bool sender_pending;
static void service_sender(void);
static void advance_tick(void)
{
    ticks++;
    assert(++waits < 500000);
    tx_space += tx_drain;
    if (on_wait) on_wait();
}

BaseType_t xTaskCreate(TaskFunction_t fn, const char *name, uint32_t stack, void *arg,
                       UBaseType_t prio, TaskHandle_t *out)
{
    assert(fn && stack && prio && !arg && out);
    if (!strcmp(name, "uart1_rx")) {
        assert(++readers == 1);
        rx_task = fn;
        *out = &rx_task;
    } else {
        assert(!strcmp(name, "data_pipe") && !pipe_task);
        pipe_task = fn;
        *out = &pipe_task;
    }
    return pdPASS;
}
void xTaskNotifyGive(TaskHandle_t task)
{
    if (task == &sender_pending) {
        sender_pending = true;
        return;
    }
    assert(task == &pipe_task);
    pthread_mutex_lock(&wake_lock);
    pending++;
    pthread_cond_signal(&wake);
    pthread_mutex_unlock(&wake_lock);
}
uint32_t ulTaskNotifyTake(BaseType_t clear, TickType_t wait)
{
    assert(clear && wait);
    service_sender();
    if (wait != portMAX_DELAY) {
        assert(wait == 1);
        advance_tick();
        return 0;
    }
    pthread_mutex_lock(&wake_lock);
    while (!pending && run_worker) pthread_cond_wait(&wake, &wake_lock);
    unsigned count = pending;
    pending = 0;
    pthread_mutex_unlock(&wake_lock);
    if (!count) {
        while (sender_pending) {
            advance_tick();
            service_sender();
        }
        pthread_exit(NULL);
    }
    return count;
}
void vTaskDelay(TickType_t delay)
{
    if (serial_reader && delay == 1) {
        serial_now += pdMS_TO_TICKS(10);
        if (on_serial_tick) on_serial_tick();
    }
}
app_mem_level_t app_mem_level(void) { return APP_MEM_NORMAL; }
SemaphoreHandle_t xSemaphoreCreateRecursiveMutexStatic(StaticSemaphore_t *p)
{ (void)p; return &serial; }
int xSemaphoreTakeRecursive(SemaphoreHandle_t m, TickType_t t)
{
    if (m == &mqtt_lock_busy) {
        assert(t == 0);
        return !mqtt_lock_busy;
    }
    return !pthread_mutex_lock(m);
}
int xSemaphoreGiveRecursive(SemaphoreHandle_t m)
{
    int ok = !pthread_mutex_unlock(m);
    if (ok && m == &serial && after_serial_unlock) {
        void (*hook)(void) = after_serial_unlock;
        after_serial_unlock = NULL;
        hook();
    }
    return ok;
}
void app_format_hex_bytes(const uint8_t *b, size_t n, char *out, size_t cap, char sep)
{ (void)b; (void)n; (void)sep; assert(cap); *out = 0; }
esp_err_t uart_get_buffered_data_len(int port, size_t *n)
{
    assert(port == UART_PORT);
    *n = serial_left;
    return ESP_OK;
}
int uart_read_bytes(int port, void *buf, uint32_t n, uint32_t ticks)
{
    assert(port == UART_PORT && n && n <= DATA_PIPE_CHUNK_MAX && !ticks);
    if (!serial_left) {
        /* Allow idle polls until a partial batch has actually been submitted. */
        if (n < DATA_PIPE_CHUNK_MAX || on_serial_tick) return 0;
        app_uart_unlock();
        pthread_exit(NULL);
    }
    if (n > serial_left) n = serial_left;
    memcpy(buf, serial_bytes, n);
    serial_bytes += n;
    serial_left -= n;
    return (int)n;
}
esp_err_t uart_get_tx_buffer_free_size(int port, size_t *n)
{
    assert(port == UART_PORT);
    *n = tx_space;
    return ESP_OK;
}
int uart_write_bytes(int port, const void *data, size_t n)
{
    assert(port == UART_PORT && n <= tx_space);
    if (tx_write_result <= 0) return tx_write_result;
    if (tx_short && n > tx_short) n = tx_short;
    if (tx_drain || paced_uart) tx_space -= n;
    capture(UART, data, n);
    return (int)n;
}

#include "nimble_mock.h"

typedef void *esp_mqtt_client_handle_t;
typedef struct {
    void *client;
    const char *topic, *data;
    int topic_len, data_len, current_data_offset, total_data_len, msg_id;
    bool retain;
} event_t, *esp_mqtt_event_handle_t;
static struct { bool connected; void *client; SemaphoreHandle_t lock; }
    s_mqtt = {true, &s_mqtt, &mqtt_lock_busy};
static bool tb;
static int outbox, enqueue_error;
static bool charge_outbox;
static unsigned enqueue_calls;
static void app_mqtt_lock(void) {}
static void app_mqtt_unlock(void) {}
static bool app_mqtt_connected_safe(void) { return s_mqtt.connected; }
static bool app_mqtt_is_thingsboard_backend(void) { return tb; }
static void *app_mqtt_client_acquire(void) { return s_mqtt.client; }
static void app_mqtt_client_release(void) {}
static int esp_mqtt_client_get_outbox_size(void *client)
{ assert(client == s_mqtt.client); return outbox; }

/* OpenSSL stands in for the SDK codec on valid Base64 test vectors. */
static int mbedtls_base64_encode(unsigned char *dst, size_t cap, size_t *len,
                                 const unsigned char *src, size_t n)
{
    if (4 * ((n + 2) / 3) >= cap) return -1;
    *len = (size_t)EVP_EncodeBlock(dst, src, (int)n);
    return 0;
}
static int mbedtls_base64_decode(unsigned char *dst, size_t cap, size_t *len,
                                 const unsigned char *src, size_t n)
{
    if (!n || n % 4 || n / 4 * 3 > cap) return -1;
    int size = EVP_DecodeBlock(dst, src, (int)n);
    if (size < 0) return -1;
    *len = (size_t)size - (src[n-1] == '=') - (src[n-2] == '=');
    return 0;
}
static int esp_mqtt_client_enqueue(void *, const char *, const char *, int, int, int, bool);
#include "transport.inc"

/* Model the dedicated sender at yield points. The blocking SDK case runs it
 * on a separate pthread, with the release controlled by the pipe worker. */
static void service_sender(void)
{
    if (sender_pending) sender_pending = app_mqtt_dp_flush(false) == DP_BUSY;
}

static bool hold_send, in_send, release_send;
static pthread_mutex_t barrier = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t ready = PTHREAD_COND_INITIALIZER;
static int esp_mqtt_client_enqueue(void *client, const char *topic, const char *data,
                                   int n, int qos, int retain, bool store)
{
    assert(client == s_mqtt.client && n > 0 && qos == 1 && !retain && store);
    const char prefix[] = "v1/devices/me/attributes/request/";
    if (tb && !strncmp(topic, prefix, sizeof(prefix) - 1)) {
        static const char expected[] = "{\"sharedKeys\":\"app_device_uuid,app_api_host,app_api_port,"
                                       "app_api_tls,app_device_name,app_binding_version"
#if APP_CLOUD_TEST
                                       ",app_api_key"
#endif
                                       "\"}";
        assert(n == (int)sizeof(expected)-1 && !memcmp(data, expected, n));
        return 99;
    }
    pthread_mutex_lock(&barrier);
    enqueue_calls++;
    if (enqueue_error) {
        int error = enqueue_error;
        enqueue_error = 0;
        pthread_mutex_unlock(&barrier);
        return error;
    }
    if (hold_send && !in_send) {
        in_send = true;
        pthread_cond_broadcast(&ready);
        while (!release_send) pthread_cond_wait(&ready, &barrier);
    }
    if (tb) {
        assert(!strcmp(topic, "v1/devices/me/telemetry"));
        cJSON *json = cJSON_ParseWithLength(data, n);
        const char *encoded = cJSON_GetStringValue(GET(json, "data"));
        uint8_t decoded[260];
        size_t len = 0;
        assert(encoded && !mbedtls_base64_decode(decoded, sizeof(decoded), &len,
                                                (const unsigned char *)encoded, strlen(encoded)));
        capture(MQTT, decoded, len);
        cJSON_Delete(json);
    } else {
        assert(!strcmp(topic, s_data_up_topic));
        capture(MQTT, data, n);
        if (charge_outbox) outbox += n + 32; /* topic, packet id and header */
    }
    pthread_mutex_unlock(&barrier);
    return 1;
}
