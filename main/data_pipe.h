#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"

/* ============================================================================
 * 数据面管道(与具体链路无关):UART1 / BLE / MQTT 三边共用同一套入站/出站/路由/统计
 * (P1-11/1.3-94:UART1 入站读取任务见 uart.c app_uart1_rx_task,三边双向自本版起成立)
 *
 * 设计约束(与官方/既有规则一致):
 *   - 任务上下文调用 data_pipe_feed()，不等待队列空间，不在 ISR 调用
 *     (GATT 回调禁止耗时操作;UART 单读者任务也不能被拖住)
 *   - 唯一的出站执行者是 data_pipe 任务:按路由位图把字节写到对端端口
 *   - 分源静态队列，一次 feed 整条入队或整条拒绝。出站仍按块尽力转发
 *   - 命令帧永不进管道(BLE 行重组器/MQTT RPC 各自拦截,见 1.3-31/1.3-32)
 * ========================================================================== */

typedef enum {
    DATA_PORT_UART1 = 0,
    DATA_PORT_BLE = 1,
    DATA_PORT_MQTT = 2,
    DATA_PORT_MAX
} data_port_t;

#define DATA_PORT_MASK(p) (1u << (unsigned)(p))
#define DATA_PORT_ALL_MASK  ((1u << DATA_PORT_MAX) - 1u)

/* 单块上限(GATT 单次写入的落地容量必须 ≥ 本值,否则大帧在 BLE 写这一层被
 * 静默拒绝 —— bt_gatts.c 用 _Static_assert 钉死这个跨模块不变量,1.3-46) */
#define DATA_PIPE_CHUNK_MAX   256
#define DATA_PIPE_MQTT_MAX   4096  /* DP-01 自定义下行，超出 4 槽的尾部按需分配 */

/* UART/MQTT 短写为终态。BLE 每次最多提交一条通知，正数推进偏移。
 * 各端口返回 0 均为终态。仅当确定本次调用没有受理任何字节且可稍后
 * 重试时才能返回 BUSY。计入本地缓冲不代表对端已收到。 */
#define DATA_PIPE_WRITE_BUSY SIZE_MAX
#define DATA_PIPE_BUSY_MS 2000u  /* 单块等待，不占用新的队列或任务 */
typedef size_t (*data_port_write_fn)(const uint8_t *data, size_t len, void *ctx);

typedef struct {
    uint32_t rx[DATA_PORT_MAX];      /* 成功入队字节 */
    uint32_t tx[DATA_PORT_MAX];      /* 各端口接受的字节（含已交给聚合缓冲的字节） */
    uint32_t dropped[DATA_PORT_MAX]; /* 端口未接受的字节，含部分发送的剩余字节 */
    uint32_t busy_timeout[DATA_PORT_MAX]; /* dropped 中因持续暂忙放弃的字节 */
    uint32_t ble_deferred; /* 因暂忙保留过的 BLE 块数 */
    uint32_t ble_partial;  /* 其中已有前缀成功的块数 */
    uint32_t ble_resumed;  /* 暂忙后完成的块数 */
    uint32_t overrun[DATA_PORT_MAX]; /* 超过容量或队列满，按整条字节计 */
    uint32_t yielded;                /* 1.3-44:出站让渡延时次数(页面流/内存紧张时主动减速) */
    uint16_t queue_depth;            /* 队列容量(块) */
    uint16_t queue_high_water;       /* 队列最高占用(块,看要不要继续加深) */
    uint32_t offered[DATA_PORT_MAX]; /* 有效输入字节 = rx + overrun + no_mem + stale_input（按 32 位回绕） */
    uint32_t stale[DATA_PORT_MAX];   /* 按来源计，路由切换后未继续转发的字节 */
    uint32_t stale_input[DATA_PORT_MAX]; /* 读取或重组期间路由已切换 */
    uint32_t no_mem[DATA_PORT_MAX];  /* MQTT 尾部分配失败，整条丢弃字节 */
    uint16_t queue_used[DATA_PORT_MAX]; /* 当前占用槽数，含预留 */
    uint16_t queue_peak[DATA_PORT_MAX]; /* 各来源占用峰值 */
} data_pipe_stats_t;

esp_err_t data_pipe_init(void);
esp_err_t data_pipe_register_port(data_port_t port, data_port_write_fn write, void *ctx);
void data_pipe_set_route(data_port_t from, uint32_t dest_mask);

typedef struct {
    uint32_t saved[DATA_PORT_MAX];
    uint32_t effective[DATA_PORT_MAX];
    bool loopback;
    bool mqtt_exclusive;
} data_pipe_routes_t;

/* 一次读出三路快照。独占按已保存的 BLE/MQTT → UART1 位判定。 */
void data_pipe_get_routes(data_pipe_routes_t *out);
bool data_pipe_uart_command_allowed(void);
bool data_pipe_uart_dispatch_current(void);
/* 驱动安装后更新 UART1 目的端单块预算，其他端口仍使用 DATA_PIPE_BUSY_MS。 */
void data_pipe_set_uart_busy_ms(uint32_t ms);
/* 启动期注册。仅在 UART1 有效路由变化后，在管道临界区外通知单读者模块。 */
void data_pipe_set_uart_rx_cutover(void (*cutover)(void));

/* NVS 路由落位(1.3-07):设置"持久路由"并立即生效(回环开启时仅存档) */
void data_pipe_apply_routes(uint32_t uart1_mask, uint32_t ble_mask, uint32_t mqtt_mask);

/* 回环:开 = 每端口把入站字节回写**自身**
 * (BLE<->BLE / UART1<->UART1 / MQTT<->MQTT),关 = 恢复 data_pipe_apply_routes 落位的路由。
 * 运行期生效、不落 NVS(重启即恢复,不影响产品行为)。 */
void data_pipe_set_loopback(bool on);
bool data_pipe_loopback(void);
uint32_t data_pipe_ble_session(void);
bool data_pipe_ble_loopback(bool on, uint32_t session);
void data_pipe_ble_disconnected(void);
void data_pipe_ble_tx_changed(void); /* DATA 订阅变更，与 CMD 会话独立 */
bool data_pipe_ble_dispatch_current(void); /* 仅供同步发送回调在提交前复核 */

/* 延迟入队的输入在接收开始时一次捕获。路由失效淘汰整个输入，
 * DATA 订阅失效只取消 BLE 投递，其他目的端继续工作。 */
typedef struct {
    uint32_t generation;
    uint32_t ble_epoch;
} data_pipe_input_t;

data_pipe_input_t data_pipe_input_snapshot(data_port_t port);
bool data_pipe_feed_at(data_port_t port, const uint8_t *data, size_t len, data_pipe_input_t input);

/* 入站:任务上下文。true 只表示全部入队，false 不会留下部分数据。 */
bool data_pipe_feed(data_port_t port, const uint8_t *data, size_t len);

void data_pipe_set_enabled(bool on);
bool data_pipe_enabled(void);
bool data_pipe_port_registered(data_port_t port);
void data_pipe_get_stats(data_pipe_stats_t *out);
