#include <stdlib.h>
#include <string.h>

#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "data_pipe.h"
#include "mem_guard.h"

static const char *TAG = "data_pipe";

#define DATA_PIPE_TASK_STACK 4096
#define DATA_PIPE_TASK_PRIO  4
#define UART_SLOTS 8
#define BLE_SLOTS  4
#define MQTT_SLOTS 4
#define TOTAL_SLOTS (UART_SLOTS + BLE_SLOTS + MQTT_SLOTS)

/* 一个槽通常只存一个块。MQTT 长消息的末槽保留到扩展部分也已取走。 */
typedef struct {
    uint16_t len;       /* 队头为 0 表示生产者还在复制，不可读 */
    uint16_t offset;
    uint32_t generation;
    uint8_t data[DATA_PIPE_CHUNK_MAX];
} data_pipe_slot_t;

typedef struct {
    data_pipe_slot_t *slots;
    uint8_t capacity;
    uint8_t head;
    uint8_t used;       /* 包含已预留、尚未发布的槽 */
} data_pipe_queue_t;

typedef struct {
    data_port_write_fn write;
    void *ctx;
    uint32_t route_mask;
    uint32_t configured_mask;
    uint32_t generation;
} data_pipe_port_t;

static data_pipe_slot_t s_slots[TOTAL_SLOTS];
static data_pipe_queue_t s_queues[DATA_PORT_MAX] = {
    [DATA_PORT_UART1] = { .slots = s_slots, .capacity = UART_SLOTS },
    [DATA_PORT_BLE] = { .slots = s_slots + UART_SLOTS, .capacity = BLE_SLOTS },
    [DATA_PORT_MQTT] = { .slots = s_slots + UART_SLOTS + BLE_SLOTS, .capacity = MQTT_SLOTS },
};
static uint8_t *s_mqtt_tail;
static data_pipe_port_t s_ports[DATA_PORT_MAX];
static TaskHandle_t s_worker;
static portMUX_TYPE s_lock = portMUX_INITIALIZER_UNLOCKED;
static bool s_enabled;
static bool s_loopback;
static data_pipe_stats_t s_stats;
static uint32_t s_ble_session;

typedef struct {
    unsigned src;
    uint32_t generation;
    uint32_t mask;
} dispatch_t;

/* 唯一出站任务同步调用 UART 回调，拿到 UART 锁后可再检查一次。 */
static dispatch_t s_uart_dispatch;

static void record_depth_locked(data_port_t port)
{
    uint16_t used = s_queues[port].used;
    s_stats.queue_used[port] = used;
    if (used > s_stats.queue_peak[port]) {
        s_stats.queue_peak[port] = used;
    }
    uint16_t total = s_queues[DATA_PORT_UART1].used + s_queues[DATA_PORT_BLE].used +
                     s_queues[DATA_PORT_MQTT].used;
    if (total > s_stats.queue_high_water) {
        s_stats.queue_high_water = total;
    }
}

uint32_t data_pipe_route_generation(data_port_t port)
{
    portENTER_CRITICAL(&s_lock);
    uint32_t generation = (unsigned)port < DATA_PORT_MAX ? s_ports[port].generation : 0;
    portEXIT_CRITICAL(&s_lock);
    return generation;
}

/* 先在锁内为整条输入占位。消费者只看队头，先完成的后续消息不能越过它。
 * 入队复制、长消息的按需分配、唤醒和端口 IO 均在锁外。 */
static bool feed(data_port_t port, const uint8_t *data, size_t len, const uint32_t *expected)
{
    if ((unsigned)port >= DATA_PORT_MAX || data == NULL || len == 0) {
        return false;
    }
    data_pipe_queue_t *q = &s_queues[port];
    const size_t fixed = q->capacity * DATA_PIPE_CHUNK_MAX;
    const size_t limit = port == DATA_PORT_MQTT ? DATA_PIPE_MQTT_MAX : fixed;
    const size_t blocks = len > fixed ? q->capacity : 1 + (len - 1) / DATA_PIPE_CHUNK_MAX;

    portENTER_CRITICAL(&s_lock);
    TaskHandle_t worker = s_worker;
    if (!s_enabled || worker == NULL) {
        portEXIT_CRITICAL(&s_lock);
        return false;
    }
    uint32_t generation = s_ports[port].generation;
    if (expected && *expected != generation) {
        s_stats.offered[port] += (uint32_t)len;
        s_stats.stale_input[port] += (uint32_t)len;
        portEXIT_CRITICAL(&s_lock);
        return false;
    }
    if (len > limit || q->used + blocks > q->capacity) {
        s_stats.offered[port] += (uint32_t)len;
        s_stats.overrun[port] += (uint32_t)len;
        portEXIT_CRITICAL(&s_lock);
        ESP_LOGW(TAG, "queue full (port %u), dropped %u byte(s)", (unsigned)port, (unsigned)len);
        return false;
    }
    unsigned start = (q->head + q->used) % q->capacity;
    q->slots[start].len = 0;
    q->used += blocks;
    record_depth_locked(port);
    portEXIT_CRITICAL(&s_lock);

    /* DP-01 允许自定义 MQTT 下行到 4096 B。超过 1 KiB 时只分配尾部，
     * 一次占满 MQTT 全队列，失败时没有其他 MQTT 消息需要挪动。 */
    uint8_t *tail = NULL;
    if (len > fixed) {
        tail = malloc(len - fixed);
        if (tail == NULL) {
            portENTER_CRITICAL(&s_lock);
            q->used = 0;
            record_depth_locked(port);
            s_stats.offered[port] += (uint32_t)len;
            s_stats.no_mem[port] += (uint32_t)len;
            portEXIT_CRITICAL(&s_lock);
            ESP_LOGW(TAG, "MQTT tail allocation failed, dropped %u byte(s)", (unsigned)len);
            return false;
        }
        memcpy(tail, data + fixed, len - fixed);
    }
    for (size_t i = 0; i < blocks; ++i) {
        data_pipe_slot_t *slot = &q->slots[(start + i) % q->capacity];
        size_t offset = i * DATA_PIPE_CHUNK_MAX;
        size_t left = len - offset;
        size_t n = left < DATA_PIPE_CHUNK_MAX ? left : DATA_PIPE_CHUNK_MAX;
        memcpy(slot->data, data + offset, n);
        slot->offset = 0;
        slot->generation = generation;
        if (i != 0) {
            slot->len = (uint16_t)(i + 1 == blocks ? left : n);
        }
    }

    portENTER_CRITICAL(&s_lock);
    if (tail != NULL) {
        s_mqtt_tail = tail;
    }
    q->slots[start].len = (uint16_t)(len < DATA_PIPE_CHUNK_MAX ? len : DATA_PIPE_CHUNK_MAX);
    s_stats.offered[port] += (uint32_t)len;
    s_stats.rx[port] += (uint32_t)len;
    portEXIT_CRITICAL(&s_lock);
    xTaskNotifyGive(worker);
    return true;
}

bool data_pipe_feed(data_port_t port, const uint8_t *data, size_t len)
{
    return feed(port, data, len, NULL);
}

bool data_pipe_feed_at(data_port_t port, const uint8_t *data, size_t len, uint32_t generation)
{
    return feed(port, data, len, &generation);
}

/* 单消费者。每次最多复制 256 B，下一次从下一个来源开始找。 */
static size_t take_next(uint8_t *data, dispatch_t *route)
{
    static unsigned next;
    uint8_t *retired = NULL;
    size_t n = 0;

    portENTER_CRITICAL(&s_lock);
    for (unsigned i = 0; i < DATA_PORT_MAX; ++i) {
        unsigned src = (next + i) % DATA_PORT_MAX;
        data_pipe_queue_t *q = &s_queues[src];
        data_pipe_slot_t *slot = &q->slots[q->head];
        if (q->used == 0 || slot->len == 0) {
            continue;
        }
        n = slot->len - slot->offset;
        if (n > DATA_PIPE_CHUNK_MAX) {
            n = DATA_PIPE_CHUNK_MAX;
        }
        const uint8_t *bytes = slot->offset == 0 ? slot->data :
                               s_mqtt_tail + (slot->offset - DATA_PIPE_CHUNK_MAX);
        memcpy(data, bytes, n);
        slot->offset += n;
        if (slot->offset == slot->len) {
            if (slot->len > DATA_PIPE_CHUNK_MAX) {
                retired = s_mqtt_tail;
                s_mqtt_tail = NULL;
            }
            q->head = (q->head + 1) % q->capacity;
            q->used--;
            record_depth_locked(src);
        }
        *route = (dispatch_t){src, slot->generation, s_ports[src].route_mask};
        if (slot->generation != s_ports[src].generation) {
            s_stats.stale[src] += n;
            route->mask = 0;
        }
        next = (src + 1) % DATA_PORT_MAX;
        break;
    }
    portEXIT_CRITICAL(&s_lock);
    if (retired != NULL) {
        free(retired);
    }
    return n;
}

static void data_pipe_task(void *arg)
{
    uint8_t data[DATA_PIPE_CHUNK_MAX];
    (void)arg;
    for (;;) {
        dispatch_t route;
        size_t n = take_next(data, &route);
        if (n == 0) {
            /* 先查队列，再等通知。空检查与等待之间的入队通知也会保留。 */
            ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
            continue;
        }
        if (!route.mask) {
            continue;
        }
        if (app_mem_level() == APP_MEM_CRITICAL) {
            vTaskDelay(pdMS_TO_TICKS(10));
            portENTER_CRITICAL(&s_lock);
            s_stats.yielded++;
            portEXIT_CRITICAL(&s_lock);
        }
        for (unsigned dst = 0; dst < DATA_PORT_MAX; ++dst) {
            if ((route.mask & DATA_PORT_MASK(dst)) == 0) {
                continue;
            }
            portENTER_CRITICAL(&s_lock);
            if (s_ports[route.src].generation != route.generation) {
                s_stats.stale[route.src] += n;
                portEXIT_CRITICAL(&s_lock);
                break;
            }
            if (dst == DATA_PORT_UART1) {
                s_uart_dispatch = route;
            }
            data_pipe_port_t p = s_ports[dst];
            portEXIT_CRITICAL(&s_lock);
            bool sent = p.write != NULL && p.write(data, n, p.ctx);
            portENTER_CRITICAL(&s_lock);
            if (sent) {
                s_stats.tx[dst] += n;
            } else {
                s_stats.dropped[dst] += n;
            }
            portEXIT_CRITICAL(&s_lock);
        }
    }
}

esp_err_t data_pipe_init(void)
{
    if (s_worker != NULL) {
        return ESP_OK;
    }
    TaskHandle_t worker;
    if (xTaskCreate(data_pipe_task, "data_pipe", DATA_PIPE_TASK_STACK, NULL,
                    DATA_PIPE_TASK_PRIO, &worker) != pdPASS) {
        ESP_LOGE(TAG, "task create failed");
        return ESP_FAIL;
    }
    portENTER_CRITICAL(&s_lock);
    s_stats.queue_depth = TOTAL_SLOTS;
    s_worker = worker;
    portEXIT_CRITICAL(&s_lock);
    ESP_LOGI(TAG, "data pipe ready (chunk=%u, uart=%u ble=%u mqtt=%u)",
             (unsigned)DATA_PIPE_CHUNK_MAX, (unsigned)UART_SLOTS, (unsigned)BLE_SLOTS, (unsigned)MQTT_SLOTS);
    return ESP_OK;
}

esp_err_t data_pipe_register_port(data_port_t port, data_port_write_fn write, void *ctx)
{
    if ((unsigned)port >= DATA_PORT_MAX || write == NULL) {
        return ESP_ERR_INVALID_ARG;
    }
    portENTER_CRITICAL(&s_lock);
    s_ports[port].write = write;
    s_ports[port].ctx = ctx;
    portEXIT_CRITICAL(&s_lock);
    ESP_LOGI(TAG, "port %u registered", (unsigned)port);
    return ESP_OK;
}

bool data_pipe_port_registered(data_port_t port)
{
    portENTER_CRITICAL(&s_lock);
    bool ok = (unsigned)port < DATA_PORT_MAX && s_ports[port].write != NULL;
    portEXIT_CRITICAL(&s_lock);
    return ok;
}

static void set_effective_locked(unsigned src, uint32_t mask)
{
    if (s_ports[src].route_mask != mask) {
        s_ports[src].route_mask = mask;
        s_ports[src].generation++;
    }
}

static bool mqtt_exclusive_locked(void)
{
    const uint32_t uart = DATA_PORT_MASK(DATA_PORT_UART1);
    return (s_ports[DATA_PORT_MQTT].configured_mask & uart) &&
           !(s_ports[DATA_PORT_BLE].configured_mask & uart);
}

bool data_pipe_uart_command_allowed(void)
{
    portENTER_CRITICAL(&s_lock);
    bool allowed = !mqtt_exclusive_locked();
    portEXIT_CRITICAL(&s_lock);
    return allowed;
}

bool data_pipe_uart_dispatch_current(void)
{
    portENTER_CRITICAL(&s_lock);
    bool current = s_uart_dispatch.generation == s_ports[s_uart_dispatch.src].generation;
    portEXIT_CRITICAL(&s_lock);
    return current;
}

void data_pipe_get_routes(data_pipe_routes_t *out)
{
    portENTER_CRITICAL(&s_lock);
    for (unsigned i = 0; i < DATA_PORT_MAX; ++i) {
        out->saved[i] = s_ports[i].configured_mask;
        out->effective[i] = s_ports[i].route_mask;
    }
    out->loopback = s_loopback;
    out->mqtt_exclusive = mqtt_exclusive_locked();
    portEXIT_CRITICAL(&s_lock);
}

void data_pipe_set_route(data_port_t from, uint32_t dest_mask)
{
    if ((unsigned)from < DATA_PORT_MAX) {
        portENTER_CRITICAL(&s_lock);
        set_effective_locked(from, dest_mask & DATA_PORT_ALL_MASK);
        portEXIT_CRITICAL(&s_lock);
    }
}

void data_pipe_apply_routes(uint32_t uart1_mask, uint32_t ble_mask, uint32_t mqtt_mask)
{
    const uint32_t masks[] = {uart1_mask & DATA_PORT_ALL_MASK, ble_mask & DATA_PORT_ALL_MASK,
                              mqtt_mask & DATA_PORT_ALL_MASK};
    portENTER_CRITICAL(&s_lock);
    for (unsigned i = 0; i < DATA_PORT_MAX; ++i) {
        s_ports[i].configured_mask = masks[i];
        if (!s_loopback) {
            set_effective_locked(i, masks[i]);
        }
    }
    bool loopback = s_loopback;
    portEXIT_CRITICAL(&s_lock);
    ESP_LOGI(TAG, "routes applied: uart1=0x%lx ble=0x%lx mqtt=0x%lx (loopback=%d)",
             (unsigned long)masks[DATA_PORT_UART1], (unsigned long)masks[DATA_PORT_BLE],
             (unsigned long)masks[DATA_PORT_MQTT], (int)loopback);
}

static void loopback_locked(bool on)
{
    s_loopback = on;
    for (unsigned i = 0; i < DATA_PORT_MAX; ++i) {
        set_effective_locked(i, on ? DATA_PORT_MASK(i) : s_ports[i].configured_mask);
    }
}

void data_pipe_set_loopback(bool on)
{
    portENTER_CRITICAL(&s_lock);
    loopback_locked(on);
    portEXIT_CRITICAL(&s_lock);
}

uint32_t data_pipe_ble_session(void)
{
    portENTER_CRITICAL(&s_lock);
    uint32_t session = s_ble_session;
    portEXIT_CRITICAL(&s_lock);
    return session;
}

bool data_pipe_ble_loopback(bool on, uint32_t session)
{
    portENTER_CRITICAL(&s_lock);
    bool current = session == s_ble_session;
    if (current) {
        loopback_locked(on);
    }
    portEXIT_CRITICAL(&s_lock);
    return current;
}

void data_pipe_ble_disconnected(void)
{
    portENTER_CRITICAL(&s_lock);
    s_ble_session++;
    if (s_loopback) {
        loopback_locked(false);
    }
    portEXIT_CRITICAL(&s_lock);
}

bool data_pipe_loopback(void)
{
    portENTER_CRITICAL(&s_lock);
    bool on = s_loopback;
    portEXIT_CRITICAL(&s_lock);
    return on;
}

void data_pipe_set_enabled(bool on)
{
    portENTER_CRITICAL(&s_lock);
    s_enabled = on;
    portEXIT_CRITICAL(&s_lock);
    ESP_LOGI(TAG, "data pipe %s", on ? "enabled" : "disabled");
}

bool data_pipe_enabled(void)
{
    portENTER_CRITICAL(&s_lock);
    bool enabled = s_enabled;
    portEXIT_CRITICAL(&s_lock);
    return enabled;
}

void data_pipe_get_stats(data_pipe_stats_t *out)
{
    if (out != NULL) {
        portENTER_CRITICAL(&s_lock);
        *out = s_stats;
        portEXIT_CRITICAL(&s_lock);
    }
}
