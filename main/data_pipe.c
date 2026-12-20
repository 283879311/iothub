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
    uint32_t ble_epoch;  /* 接收开始时的 DATA 订阅，含长消息尾部 */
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
static uint32_t s_ble_tx_epoch;

typedef struct {
    unsigned src;
    uint32_t generation;
    uint32_t mask;
} dispatch_t;

/* 唯一出站任务同步调用 UART 回调，拿到 UART 锁后可再检查一次。 */
static dispatch_t s_uart_dispatch;
static TickType_t s_uart_busy_ticks = pdMS_TO_TICKS(DATA_PIPE_BUSY_MS);
static void (*s_uart_rx_cutover)(void);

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

data_pipe_input_t data_pipe_input_snapshot(data_port_t port)
{
    portENTER_CRITICAL(&s_lock);
    data_pipe_input_t input = {
        .generation = (unsigned)port < DATA_PORT_MAX ? s_ports[port].generation : 0,
        .ble_epoch = s_ble_tx_epoch,
    };
    portEXIT_CRITICAL(&s_lock);
    return input;
}

/* 先在锁内为整条输入占位。消费者只看队头，先完成的后续消息不能越过它。
 * 入队复制、长消息的按需分配、唤醒和端口 IO 均在锁外。 */
static bool feed(data_port_t port, const uint8_t *data, size_t len, const data_pipe_input_t *expected)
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
    uint32_t ble_epoch = expected ? expected->ble_epoch : s_ble_tx_epoch;
    if (expected && expected->generation != generation) {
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
        slot->ble_epoch = ble_epoch;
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

bool data_pipe_feed_at(data_port_t port, const uint8_t *data, size_t len, data_pipe_input_t input)
{
    return feed(port, data, len, &input);
}

/* 唯一消费者持有队头直到本块所有目的端处理完成。生产者只写未占用的槽，
 * 因此可以直接引用槽和 MQTT 长消息的尾部，无需额外拷贝或再开一组队列。 */
typedef struct {
    const uint8_t *data;
    size_t len;
    dispatch_t route;
    TickType_t since;
    uint32_t ble_epoch;
    uint16_t ble_offset;
    bool ble_waited;
} pending_t;

static bool peek_block(unsigned src, pending_t *block)
{
    data_pipe_queue_t *q = &s_queues[src];
    portENTER_CRITICAL(&s_lock);
    data_pipe_slot_t *slot = &q->slots[q->head];
    if (!q->used || !slot->len) {
        portEXIT_CRITICAL(&s_lock);
        return false;
    }
    size_t left = slot->len - slot->offset;
    block->len = left < DATA_PIPE_CHUNK_MAX ? left : DATA_PIPE_CHUNK_MAX;
    block->data = slot->offset == 0 ? slot->data :
                  s_mqtt_tail + (slot->offset - DATA_PIPE_CHUNK_MAX);
    block->ble_epoch = slot->ble_epoch;
    block->ble_offset = 0;
    block->ble_waited = false;
    block->route = (dispatch_t){src, slot->generation, s_ports[src].route_mask};
    if (slot->generation != s_ports[src].generation) {
        s_stats.stale[src] += block->len;
        block->route.mask = 0;
    }
    portEXIT_CRITICAL(&s_lock);
    block->since = xTaskGetTickCount();
    return true;
}

/* 同一时刻只允许一个来源续发未完成的 BLE 块。其他目的端照常调度。
 * 指针只在唯一的 data_pipe 任务和它同步调用的 BLE 回调中使用。 */
static pending_t *s_ble_owner;

bool data_pipe_ble_dispatch_current(void)
{
    const pending_t *b = s_ble_owner;
    portENTER_CRITICAL(&s_lock);
    bool current = b && b->ble_epoch == s_ble_tx_epoch &&
                   b->route.generation == s_ports[b->route.src].generation;
    portEXIT_CRITICAL(&s_lock);
    return current;
}

void data_pipe_ble_tx_changed(void)
{
    portENTER_CRITICAL(&s_lock);
    s_ble_tx_epoch++;
    portEXIT_CRITICAL(&s_lock);
}

/* BLE 的一次成功写入对应一条通知。只有尚未提交的后缀可以再试。
 * 临时让路保留队头及偏移，超时、断链或硬错误只结算剩余字节。 */
static bool dispatch_ble(pending_t *block, const data_pipe_port_t *port)
{
    if (s_ble_owner && s_ble_owner != block) return false;
    s_ble_owner = block;
    for (;;) {
        size_t left = block->len - block->ble_offset;
        size_t sent = 0;
        if (port->write && data_pipe_ble_dispatch_current()) {
            sent = port->write(block->data + block->ble_offset, left, port->ctx);
        }
        bool busy = sent == DATA_PIPE_WRITE_BUSY;
        TickType_t elapsed = xTaskGetTickCount() - block->since;
        portENTER_CRITICAL(&s_lock);
        if (busy && !block->ble_waited) {
            block->ble_waited = true;
            s_stats.ble_deferred++;
            if (block->ble_offset) s_stats.ble_partial++;
        }
        if (busy && elapsed < pdMS_TO_TICKS(DATA_PIPE_BUSY_MS)) {
            portEXIT_CRITICAL(&s_lock);
            return false;
        }
        if (busy || !sent) {
            if (busy) s_stats.busy_timeout[DATA_PORT_BLE] += left;
            s_stats.dropped[DATA_PORT_BLE] += left;
        } else {
            s_stats.tx[DATA_PORT_BLE] += sent;
            block->ble_offset += sent;
            if (sent == left && block->ble_waited) s_stats.ble_resumed++;
        }
        portEXIT_CRITICAL(&s_lock);
        if (busy || sent == 0 || sent == left) {
            s_ble_owner = NULL;
            return true;
        }
    }
}

static void release_block(pending_t *block)
{
    /* 路由切换可以在下一次 BLE 回调之前直接淘汰整个队头。 */
    if (s_ble_owner == block) s_ble_owner = NULL;
    unsigned src = block->route.src;
    data_pipe_queue_t *q = &s_queues[src];
    uint8_t *retired = NULL;
    portENTER_CRITICAL(&s_lock);
    data_pipe_slot_t *slot = &q->slots[q->head];
    slot->offset += block->len;
    if (slot->offset == slot->len) {
        if (slot->len > DATA_PIPE_CHUNK_MAX) {
            retired = s_mqtt_tail;
            s_mqtt_tail = NULL;
        }
        q->head = (q->head + 1) % q->capacity;
        q->used--;
        record_depth_locked(src);
    }
    portEXIT_CRITICAL(&s_lock);
    if (retired) free(retired);
    block->len = 0;
}

/* 只对明确没有接收任何字节的临时忙让路。短写、失败、已接受的扇出目标
 * 都不能整块重发。预算针对当前块，低速串口发送整条消息可以超过该时间。 */
static void dispatch_block(pending_t *block)
{
    dispatch_t *route = &block->route;
    for (unsigned dst = 0; dst < DATA_PORT_MAX; ++dst) {
        uint32_t bit = DATA_PORT_MASK(dst);
        if (!(route->mask & bit)) continue;
        portENTER_CRITICAL(&s_lock);
        if (s_ports[route->src].generation != route->generation) {
            /* 仅 BLE 未完成时，已经提交的通知前缀不能再计作过期。 */
            size_t done = route->mask == DATA_PORT_MASK(DATA_PORT_BLE) ? block->ble_offset : 0;
            s_stats.stale[route->src] += block->len - done;
            route->mask = 0;
            portEXIT_CRITICAL(&s_lock);
            return;
        }
        if (dst == DATA_PORT_UART1) s_uart_dispatch = *route;
        TickType_t limit = dst == DATA_PORT_UART1 ? s_uart_busy_ticks : pdMS_TO_TICKS(DATA_PIPE_BUSY_MS);
        data_pipe_port_t p = s_ports[dst];
        portEXIT_CRITICAL(&s_lock);

        if (dst == DATA_PORT_BLE) {
            if (dispatch_ble(block, &p)) route->mask &= ~bit;
            continue;
        }
        size_t sent = p.write ? p.write(block->data, block->len, p.ctx) : 0;
        bool busy = sent == DATA_PIPE_WRITE_BUSY;
        if (busy) {
            if (xTaskGetTickCount() - block->since < limit) continue;
            sent = 0;
        }
        route->mask &= ~bit;
        portENTER_CRITICAL(&s_lock);
        s_stats.tx[dst] += sent;
        s_stats.dropped[dst] += block->len - sent;
        if (busy) s_stats.busy_timeout[dst] += block->len;
        portEXIT_CRITICAL(&s_lock);
    }
}

static void data_pipe_task(void *arg)
{
    pending_t pending[DATA_PORT_MAX] = {0};
    unsigned first = 0;
    (void)arg;
    for (;;) {
        bool progressed = false, waiting = false;
        for (unsigned i = 0; i < DATA_PORT_MAX; ++i) {
            unsigned src = (first + i) % DATA_PORT_MAX;
            pending_t *block = &pending[src];
            if (!block->len) {
                if (!peek_block(src, block)) continue;
                if (block->route.mask && app_mem_level() == APP_MEM_CRITICAL) {
                    vTaskDelay(pdMS_TO_TICKS(10));
                    portENTER_CRITICAL(&s_lock);
                    s_stats.yielded++;
                    portEXIT_CRITICAL(&s_lock);
                }
            }
            dispatch_block(block);
            if (block->route.mask) {
                waiting = true;
            } else {
                release_block(block);
                progressed = true;
            }
        }
        if (!progressed) {
            /* 空闲时无限等待。有暂忙目标时最多等一拍，新来源通知可提前唤醒。 */
            ulTaskNotifyTake(pdTRUE, waiting ? 1 : portMAX_DELAY);
            first = (first + 1) % DATA_PORT_MAX;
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

void data_pipe_set_uart_busy_ms(uint32_t ms)
{
    if (ms < DATA_PIPE_BUSY_MS) ms = DATA_PIPE_BUSY_MS;
    TickType_t ticks = pdMS_TO_TICKS(ms);
    portENTER_CRITICAL(&s_lock);
    s_uart_busy_ticks = ticks;
    portEXIT_CRITICAL(&s_lock);
}

void data_pipe_set_uart_rx_cutover(void (*cutover)(void))
{
    portENTER_CRITICAL(&s_lock);
    s_uart_rx_cutover = cutover;
    portEXIT_CRITICAL(&s_lock);
}

/* 与 end_route_update 配对。回调可能取 UART 锁，不能在 s_lock 内调用。 */
static uint32_t begin_route_update(void)
{
    portENTER_CRITICAL(&s_lock);
    return s_ports[DATA_PORT_UART1].generation;
}

static void end_route_update(uint32_t before)
{
    void (*cutover)(void) = before != s_ports[DATA_PORT_UART1].generation ? s_uart_rx_cutover : NULL;
    portEXIT_CRITICAL(&s_lock);
    if (cutover) cutover();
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
        uint32_t before = begin_route_update();
        set_effective_locked(from, dest_mask & DATA_PORT_ALL_MASK);
        end_route_update(before);
    }
}

void data_pipe_apply_routes(uint32_t uart1_mask, uint32_t ble_mask, uint32_t mqtt_mask)
{
    const uint32_t masks[] = {uart1_mask & DATA_PORT_ALL_MASK, ble_mask & DATA_PORT_ALL_MASK,
                              mqtt_mask & DATA_PORT_ALL_MASK};
    uint32_t before = begin_route_update();
    for (unsigned i = 0; i < DATA_PORT_MAX; ++i) {
        s_ports[i].configured_mask = masks[i];
        if (!s_loopback) {
            set_effective_locked(i, masks[i]);
        }
    }
    bool loopback = s_loopback;
    end_route_update(before);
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
    uint32_t before = begin_route_update();
    loopback_locked(on);
    end_route_update(before);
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
    uint32_t before = begin_route_update();
    bool current = session == s_ble_session;
    if (current) {
        loopback_locked(on);
    }
    end_route_update(before);
    return current;
}

void data_pipe_ble_disconnected(void)
{
    uint32_t before = begin_route_update();
    s_ble_session++;
    s_ble_tx_epoch++;
    if (s_loopback) {
        loopback_locked(false);
    }
    end_route_update(before);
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
