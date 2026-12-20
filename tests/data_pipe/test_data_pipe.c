/* make -C tests/data_pipe run (Linux, C11, pthreads, timeout).
 * Real pipe and MQTT assembler, mock task notifications and destinations.
 * Only writes local build products. PASS on stdout and exit 0 are required.
 * Does not measure device timing, heap availability or physical delivery. */
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "freertos/task.h"
#include "data_pipe.h"
#include "mem_guard.h"
#include "mqtt_rx.h"

#define UART DATA_PORT_UART1
#define BLE DATA_PORT_BLE
#define MQTT DATA_PORT_MQTT
#define RUNS 1000
static TaskFunction_t task;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed = PTHREAD_COND_INITIALIZER;
static unsigned pending;
static bool stop, paused, resume_copy, fail_alloc;
static unsigned allocations, releases;
static uint8_t message[DATA_PIPE_MQTT_MAX + 1], held[600];
static unsigned ports[] = {UART, BLE, MQTT};
static int failed_dst = -1;
static bool switch_at_uart;
static app_mem_level_t pressure;
static unsigned delays;

void host_log_sink(const char *tag, const char *fmt, ...) { (void)tag; (void)fmt; }
app_mem_level_t app_mem_level(void) { return pressure; }
TickType_t xTaskGetTickCount(void) { return 0; }
void vTaskDelay(TickType_t ticks) { assert(ticks == pdMS_TO_TICKS(10)); delays++; }

BaseType_t xTaskCreate(TaskFunction_t fn, const char *name, uint32_t stack,
                       void *arg, UBaseType_t prio, TaskHandle_t *out)
{
    assert(!task && name && stack == 4096 && !arg && prio == 4);
    task = fn;
    *out = &task;
    return pdPASS;
}

void xTaskNotifyGive(TaskHandle_t handle)
{
    assert(handle == &task);
    pthread_mutex_lock(&lock);
    pending++;
    pthread_cond_broadcast(&changed);
    pthread_mutex_unlock(&lock);
}

uint32_t ulTaskNotifyTake(BaseType_t clear, TickType_t wait)
{
    assert(clear && wait == portMAX_DELAY);
    pthread_mutex_lock(&lock);
    while (!pending && !stop) pthread_cond_wait(&changed, &lock);
    unsigned count = pending;
    pending = 0;
    pthread_mutex_unlock(&lock);
    if (!count) pthread_exit(NULL);  /* test shutdown only after the worker went idle */
    return count;
}

void *pipe_malloc(size_t size)
{
    assert(size > 0 && size <= 3072);
    if (fail_alloc) return NULL;
    allocations++;
    return malloc(size);
}

void pipe_free(void *ptr)
{
    assert(ptr);
    releases++;
    free(ptr);
}

void *pipe_copy(void *dst, const void *src, size_t size)
{
    if (src == held + DATA_PIPE_CHUNK_MAX) {
        pthread_mutex_lock(&lock);
        paused = true;
        pthread_cond_broadcast(&changed);
        while (!resume_copy) pthread_cond_wait(&changed, &lock);
        pthread_mutex_unlock(&lock);
    }
    return memcpy(dst, src, size);
}

static data_pipe_stats_t stats(void)
{
    data_pipe_stats_t s;
    data_pipe_get_stats(&s);
    for (int i = 0; i < DATA_PORT_MAX; i++)
        assert(s.offered[i] == s.rx[i] + s.overrun[i] + s.no_mem[i] + s.stale_input[i]);
    return s;
}

typedef struct { size_t len; uint8_t bytes[RUNS * 600]; } stream_t;
static stream_t observed[DATA_PORT_MAX], expected[DATA_PORT_MAX];
static unsigned order[16], writes;

static void append(stream_t *stream, const uint8_t *data, size_t n)
{
    assert(stream->len + n <= sizeof(stream->bytes));
    memcpy(stream->bytes + stream->len, data, n);
    stream->len += n;
}

static size_t capture(const uint8_t *data, size_t n, void *ctx)
{
    unsigned dst = *(unsigned *)ctx;
    assert(n && n <= DATA_PIPE_CHUNK_MAX && stats().queue_depth == 16);
    if (dst == UART) {
        assert(data_pipe_uart_dispatch_current());
        if (switch_at_uart) {
            switch_at_uart = false;
            data_pipe_apply_routes(4, 0, 1);
            assert(!data_pipe_uart_dispatch_current());
            return 0;
        }
    }
    if ((int)dst == failed_dst) return 0;
    if (writes < 16) order[writes] = dst;
    writes++;
    append(&observed[dst], data, n);
    return n;
}

static void *consume(void *arg)
{
    task(arg);
    return NULL;
}

static pthread_t start_worker(bool drain_only)
{
    pthread_t thread;
    writes = 0;
    for (int i = 0; i < DATA_PORT_MAX; i++) observed[i].len = 0;
    stop = drain_only;
    assert(!pthread_create(&thread, NULL, consume, NULL));
    return thread;
}

static void drain(void)
{
    assert(!pthread_join(start_worker(true), NULL));
    assert(allocations == releases);
}

static void test_admission(void)
{
    assert(data_pipe_feed(MQTT, message, 1));
    assert(data_pipe_feed(MQTT, message, 600));
    assert(stats().queue_used[MQTT] == 4);
    drain();
    assert(observed[MQTT].len == 601 && !memcmp(observed[MQTT].bytes + 1, message, 600));

    assert(data_pipe_feed(MQTT, message, 512));
    data_pipe_stats_t before = stats();
    assert(!data_pipe_feed(MQTT, message, 600));
    data_pipe_stats_t after = stats();
    assert(after.rx[MQTT] == before.rx[MQTT] && after.queue_used[MQTT] == 2);
    assert(after.overrun[MQTT] - before.overrun[MQTT] == 600);
    drain();
    assert(observed[MQTT].len == 512 && !memcmp(observed[MQTT].bytes, message, 512));
    assert(!allocations);
}

static void test_isolation(void)
{
    const unsigned capacity[] = {8, 4, 4};
    for (unsigned src = 0; src < DATA_PORT_MAX; src++) {
        for (unsigned n = 0; n < capacity[src]; n++) assert(data_pipe_feed(src, message, 256));
        assert(!data_pipe_feed(src, message, 1));
        for (unsigned i = 0; i < DATA_PORT_MAX; i++)
            if (i != src) assert(data_pipe_feed(i, message, 512));
        assert(stats().queue_peak[src] == capacity[src]);
        drain();
        assert(writes == capacity[src] + 4);
        assert(order[0] != order[1] && order[1] != order[2] && order[0] != order[2]);
        for (unsigned i = 0; i < 3; i++) assert(order[i] == order[i + 3]);
    }
    for (unsigned i = 0; i < DATA_PORT_MAX; i++)
        assert(data_pipe_feed(i, message, capacity[i] * 256));
    assert(stats().queue_high_water == 16);
    drain();
}

static void test_long_mqtt(void)
{
    const int sizes[] = {1025, 1280, 4095, 4096};
    for (unsigned i = 0; i < sizeof(sizes) / sizeof(*sizes); i++) {
        int total = sizes[i];
        char payload[sizeof(message)];
        app_mqtt_rx_t rx = {0};
        for (int offset = 0; offset < total; offset += 512) {
            int left = total - offset;
            app_mqtt_fragment_t part = {
                .topic = offset ? NULL : "down", .topic_len = offset ? 0 : 4,
                .data = (char *)message + offset, .data_len = left > 512 ? 512 : left,
                .offset = offset, .total = total, .msg_id = 1,
            };
            assert(app_mqtt_rx_push(&rx, &part, payload, sizeof(payload)) ==
                   (left > 512 ? APP_MQTT_RX_MORE : APP_MQTT_RX_COMPLETE));
        }
        assert(data_pipe_feed(MQTT, (uint8_t *)payload, total));
        memset(payload, 0, sizeof(payload));
        assert(!data_pipe_feed(MQTT, message, 1));
        assert(data_pipe_feed(BLE, message, 20));
        drain();
        assert(allocations == i + 1 && observed[BLE].len == 20);
        assert(observed[MQTT].len == (size_t)total && !memcmp(observed[MQTT].bytes, message, total));
    }
    fail_alloc = true;
    assert(!data_pipe_feed(MQTT, message, 4096));
    assert(stats().no_mem[MQTT] == 4096 && !stats().queue_used[MQTT]);
    assert(!data_pipe_feed(MQTT, message, 4097));
    assert(data_pipe_feed(MQTT, message, 1024));
    fail_alloc = false;
    drain();
    assert(observed[MQTT].len == 1024);
}

static void *slow_feed(void *arg)
{
    assert(data_pipe_feed(MQTT, arg, sizeof(held)));
    return NULL;
}

static void test_publication(bool switch_mid_copy)
{
    paused = resume_copy = false;
    data_pipe_stats_t before = stats();
    pthread_t writer;
    memcpy(held, message, sizeof(held));
    assert(!pthread_create(&writer, NULL, slow_feed, held));
    pthread_mutex_lock(&lock);
    while (!paused) pthread_cond_wait(&changed, &lock);
    pthread_mutex_unlock(&lock);
    assert(data_pipe_feed(MQTT, message + 3, 20));
    assert(data_pipe_feed(BLE, message, 20));
    assert(data_pipe_feed(UART, message, 256));
    drain();
    assert(!observed[MQTT].len && stats().queue_used[MQTT] == 4);
    assert(observed[BLE].len == 20 && observed[UART].len == 256);
    pthread_mutex_lock(&lock);
    if (switch_mid_copy) data_pipe_set_loopback(false);
    resume_copy = true;
    pthread_cond_broadcast(&changed);
    pthread_mutex_unlock(&lock);
    assert(!pthread_join(writer, NULL));
    drain();
    if (switch_mid_copy) {
        assert(writes == 0 && stats().stale[MQTT] - before.stale[MQTT] == 620);
        data_pipe_set_loopback(true);
        return;
    }
    assert(observed[MQTT].len == 620 && !memcmp(observed[MQTT].bytes, held, 600));
    assert(!memcmp(observed[MQTT].bytes + 600, message + 3, 20));
}

static void test_fanout(void)
{
    data_pipe_apply_routes(DATA_PORT_MASK(BLE) | DATA_PORT_MASK(MQTT), 0, 0);
    data_pipe_set_loopback(false);
    assert(!data_pipe_loopback());
    failed_dst = BLE;
    pressure = APP_MEM_CRITICAL;
    data_pipe_stats_t before = stats();
    assert(data_pipe_feed(UART, message, 257));
    drain();
    data_pipe_stats_t after = stats();
    assert(after.yielded - before.yielded == 2 && delays == 2);
    assert(after.dropped[BLE] - before.dropped[BLE] == 257);
    assert(after.tx[MQTT] - before.tx[MQTT] == 257 && observed[MQTT].len == 257);
    assert(!observed[UART].len && !observed[BLE].len);
    failed_dst = -1;
    pressure = APP_MEM_NORMAL;
    data_pipe_set_loopback(true);
}

static pthread_barrier_t ready;

static void *produce(void *arg)
{
    unsigned src = *(unsigned *)arg;
    uint8_t data[600];
    const size_t sizes[] = {256, 20, 600};
    size_t n = sizes[src];
    pthread_barrier_wait(&ready);
    for (unsigned seq = 0; seq < RUNS; seq++) {
        memset(data, seq + src, n);
        memcpy(data, &seq, sizeof(seq));
        if (data_pipe_feed(src, data, n)) append(&expected[src], data, n);
        if (seq % 8 == 0) sched_yield();
    }
    return NULL;
}

static void test_concurrent(void)
{
    pthread_t writers[DATA_PORT_MAX];
    data_pipe_stats_t before = stats();
    assert(!pthread_barrier_init(&ready, NULL, DATA_PORT_MAX));
    pthread_t reader = start_worker(false);
    for (unsigned i = 0; i < DATA_PORT_MAX; i++)
        assert(!pthread_create(&writers[i], NULL, produce, &ports[i]));
    for (unsigned i = 0; i < DATA_PORT_MAX; i++) assert(!pthread_join(writers[i], NULL));
    pthread_mutex_lock(&lock);
    stop = true;
    pthread_cond_broadcast(&changed);
    pthread_mutex_unlock(&lock);
    assert(!pthread_join(reader, NULL));
    assert(!pthread_barrier_destroy(&ready));
    data_pipe_stats_t after = stats();
    for (unsigned i = 0; i < DATA_PORT_MAX; i++) {
        assert(expected[i].len && observed[i].len == expected[i].len);
        assert(!memcmp(observed[i].bytes, expected[i].bytes, expected[i].len));
        assert(after.rx[i] - before.rx[i] == expected[i].len);
        assert(after.tx[i] - before.tx[i] == expected[i].len && !after.queue_used[i]);
        printf("port %u admitted %zu B, overrun %u B\n", i, expected[i].len,
               after.overrun[i] - before.overrun[i]);
    }
}

static void test_matrix(void)
{
    data_pipe_set_loopback(false);
    for (unsigned combination = 0; combination < 64; combination++) {
        unsigned mask[3] = {0}, bit = 1;
        for (unsigned src = 0; src < 3; src++) {
            for (unsigned dst = 0; dst < 3; dst++) {
                if (src == dst) continue;
                if (combination & bit) mask[src] |= 1u << dst;
                bit <<= 1;
            }
        }
        data_pipe_apply_routes(mask[UART], mask[BLE], mask[MQTT]);
        data_pipe_routes_t r;
        data_pipe_get_routes(&r);
        bool exclusive = (mask[MQTT] & 1) && !(mask[BLE] & 1);
        assert(!r.loopback && r.mqtt_exclusive == exclusive);
        assert(data_pipe_uart_command_allowed() == !exclusive);
        for (unsigned src = 0; src < 3; src++) {
            assert(r.saved[src] == mask[src] && r.effective[src] == mask[src]);
            assert(data_pipe_feed(src, message + src, 600));
            drain();
            for (unsigned dst = 0; dst < 3; dst++) {
                size_t n = (mask[src] & (1u << dst)) ? 600 : 0;
                assert(observed[dst].len == n);
                assert(!memcmp(observed[dst].bytes, message + src, n));
            }
        }
    }
    puts("PASS 64 route combinations, 192 inputs and 576 destination checks");
}

static void test_session(void)
{
    data_pipe_apply_routes(2, 1, 0);
    uint32_t session = data_pipe_ble_session();
    assert(data_pipe_ble_loopback(true, session));
    data_pipe_apply_routes(4, 0, 1);
    data_pipe_routes_t r;
    data_pipe_get_routes(&r);
    assert(r.loopback && r.mqtt_exclusive && !data_pipe_uart_command_allowed());
    assert(r.saved[UART] == 4 && r.saved[BLE] == 0 && r.saved[MQTT] == 1);
    for (unsigned i = 0; i < 3; i++) assert(r.effective[i] == (1u << i));
    assert(data_pipe_feed(UART, message, 20));
    data_pipe_ble_disconnected();
    assert(!data_pipe_ble_loopback(true, session));
    data_pipe_get_routes(&r);
    assert(!r.loopback && !memcmp(r.saved, r.effective, sizeof(r.saved)));
    drain();
    assert(writes == 0);
    session = data_pipe_ble_session();
    assert(data_pipe_ble_loopback(true, session));
    data_pipe_apply_routes(6, 1, 1);
    assert(data_pipe_ble_loopback(false, session));
    assert(data_pipe_uart_command_allowed());
    data_pipe_get_routes(&r);
    assert(!r.loopback && r.effective[UART] == 6 && r.effective[BLE] == 1);
}

static void test_switch(void)
{
    /* A route change while the UART callback is waiting must also cancel
     * the second fanout destination and all remaining chunks. */
    data_pipe_apply_routes(4, 5, 1);
    switch_at_uart = true;
    assert(data_pipe_feed(BLE, message, 600));
    drain();
    assert(!switch_at_uart && !writes);
    data_pipe_apply_routes(2, 1, 2);
    data_pipe_input_t first = data_pipe_input_snapshot(MQTT);
    data_pipe_stats_t before = stats();
    assert(data_pipe_feed_at(MQTT, message, 4096, first));
    assert(data_pipe_feed(UART, message, 256));
    data_pipe_apply_routes(2, 0, 1);
    assert(!data_pipe_feed_at(MQTT, message, 600, first));
    data_pipe_apply_routes(2, 1, 2);  /* A -> B -> A still invalidates old data */
    drain();
    assert(writes == 1 && observed[BLE].len == 256);
    assert(stats().stale[MQTT] - before.stale[MQTT] == 4096);
    assert(stats().stale_input[MQTT] - before.stale_input[MQTT] == 600);
    assert(data_pipe_feed(MQTT, message, 4096));
    data_pipe_apply_routes(2, 1, 2);
    drain();
    assert(observed[BLE].len == 4096 && !memcmp(observed[BLE].bytes, message, 4096));
}

int main(void)
{
    for (size_t i = 0; i < sizeof(message); i++) message[i] = (uint8_t)(i * 13 + i / 256);
    assert(data_pipe_init() == ESP_OK && data_pipe_init() == ESP_OK);
    assert(!data_pipe_feed(UART, message, 1));
    for (unsigned i = 0; i < DATA_PORT_MAX; i++)
        assert(data_pipe_register_port(i, capture, &ports[i]) == ESP_OK);
    data_pipe_set_enabled(true);
    data_pipe_set_loopback(true);
    test_admission();
    test_isolation();
    test_long_mqtt();
    test_publication(false);
    test_publication(true);
    test_fanout();
    test_concurrent();
    test_matrix();
    test_session();
    test_switch();
    puts("PASS data_pipe admission, isolation, MQTT, publication, fanout and concurrency");
    return 0;
}
