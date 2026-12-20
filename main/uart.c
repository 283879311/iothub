#include <ctype.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/uart.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/semphr.h"
#include "freertos/task.h"

#include "common.h"
#include "config.h"
#include "data_pipe.h"
#include "state.h"
#include "uart.h"
#include "uart_internal.h"

static const char *TAG = "uart";

extern app_config_t s_config;

uart_runtime_t s_uart = {0};
static SemaphoreHandle_t s_uart_op_mutex = NULL;
static StaticSemaphore_t s_uart_op_mutex_buf;

/* 1.3-76:UART TX ring buffer。原 tx_buffer_size=0 时 uart_write_bytes 会
 * 阻塞到数据全部发出(官方 UART 文档),data_pipe 任务被拖住 → 队列 overrun。
 * 2048 > UART_HW_FIFO_LEN,ISR 后台搬 FIFO;发送前用 free_size 做非阻塞背压。 */
#define UART_DRV_TX_BUF_SIZE 2048

/* UART1 仅有一个读者。切换只标记 RX ring 中的旧前缀，不清空新到数据。 */
#define UART1_RX_READ_LEN   DATA_PIPE_CHUNK_MAX
#define UART1_RX_IDLE_TICKS  pdMS_TO_TICKS(20)
#define UART1_RX_BATCH_TICKS pdMS_TO_TICKS(40)
#define UART1_RX_TASK_STACK 3072
#define UART1_RX_TASK_PRIO  3

static TaskHandle_t s_uart1_rx_task;
static uint8_t s_uart1_rx_buf[UART1_RX_READ_LEN];
static uint32_t s_rx_generation;
static uint32_t s_old_generation;
static size_t s_old_bytes;

/* 持 UART 锁。路由更新和读者谁先取得锁，谁记录切换时可见的旧前缀。
 * 连续 A→B→A 时重新计量尚未读走的全部字节，不能叠加旧计数。 */
static bool app_uart1_rx_sync(uint32_t generation)
{
    if (generation == s_rx_generation) return true;
    size_t buffered;
    if (uart_get_buffered_data_len(UART_PORT, &buffered) != ESP_OK) return false;
    s_old_bytes = buffered;
    s_old_generation = s_rx_generation;
    s_rx_generation = generation;
    return true;
}

static void app_uart1_rx_cutover(void)
{
    if (!app_uart_lock(pdMS_TO_TICKS(20))) return;
    if (s_uart.driver_installed) {
        /* 取锁后再读最新代次，避免较晚执行的旧回调覆盖新边界。 */
        (void)app_uart1_rx_sync(data_pipe_input_snapshot(DATA_PORT_UART1).generation);
    }
    app_uart_unlock();
}

/* 持 UART 锁调用。旧前缀独立读取，绝不和新批次拼接。 */
static int app_uart1_rx_read(data_pipe_input_t *input, size_t used)
{
    if (!s_uart.driver_installed || !app_uart1_rx_sync(input->generation)) return -1;
    size_t limit = UART1_RX_READ_LEN - used;
    if (s_old_bytes) {
        if (s_old_bytes < limit) limit = s_old_bytes;
        input->generation = s_old_generation;
    }
    int n = uart_read_bytes(UART_PORT, s_uart1_rx_buf + used, limit, 0);
    if (n > 0 && s_old_bytes) s_old_bytes -= (size_t)n;
    return n;
}

/* 一槽最多 256 B。把同一快照内的连续短读合并，满块立即交付。
 * 空闲 20 ms 就交付尾块，首字节起最多等 40 ms，低速流也能及时转发。
 * 仅单读者持有暂存数据，等待和入队期间均不持 UART 锁。 */
static void app_uart1_rx_task(void *arg)
{
    (void)arg;
    data_pipe_input_t batch = {0};
    size_t used = 0;
    TickType_t first = 0, last = 0;
    for (;;) {
        if (!app_uart_lock(pdMS_TO_TICKS(100))) continue;
        data_pipe_input_t input = data_pipe_input_snapshot(DATA_PORT_UART1);
        TickType_t now = xTaskGetTickCount();
        bool flush = used && (input.generation != batch.generation ||
                              input.ble_epoch != batch.ble_epoch ||
                              now - first >= UART1_RX_BATCH_TICKS);
        uint32_t current = input.generation;
        int n = flush ? 0 : app_uart1_rx_read(&input, used);
        app_uart_unlock();

        if (n > 0) {
            if (!used) {
                batch = input;
                first = now;
            }
            used += (size_t)n;
            last = now;
            /* 旧前缀立即按旧代次结算，不等新字节补满。 */
            flush = input.generation != current || used == UART1_RX_READ_LEN;
        } else if (used && (n < 0 || now - last >= UART1_RX_IDLE_TICKS)) {
            flush = true;
        }
        if (flush) {
            (void)data_pipe_feed_at(DATA_PORT_UART1, s_uart1_rx_buf, used, batch);
            used = 0;
        } else if (n <= 0) {
            vTaskDelay(n < 0 ? pdMS_TO_TICKS(50) : 1);
        }
    }
}

static void app_uart1_rx_task_start_once(void)
{
    if (s_uart1_rx_task != NULL) {
        return;
    }
    if (xTaskCreate(app_uart1_rx_task, "uart1_rx", UART1_RX_TASK_STACK, NULL,
                    UART1_RX_TASK_PRIO, &s_uart1_rx_task) != pdPASS) {
        s_uart1_rx_task = NULL;
        ESP_LOGW(TAG, "uart1 rx task create failed (UART1 inbound disabled)");
        return;
    }
    ESP_LOGI(TAG, "uart1 rx reader started (inbound -> data_pipe, chunk=%u)",
             (unsigned)UART1_RX_READ_LEN);
}


static void app_uart_set_apply_error(const char *error_key)
{
    app_copy_string(s_uart.last_apply_error, sizeof(s_uart.last_apply_error),
                    error_key != NULL ? error_key : "uart_apply_failed");
}

/* 只在驱动已安装且持有 UART 锁时读取。ESP-IDF 的停止位枚举不等于位数。 */
static bool read_driver_params(app_uart_params_t *params)
{
    uart_word_length_t bits;
    uart_stop_bits_t stop;
    if (uart_get_baudrate(UART_PORT, &params->baudrate) != ESP_OK ||
        uart_get_word_length(UART_PORT, &bits) != ESP_OK ||
        uart_get_stop_bits(UART_PORT, &stop) != ESP_OK ||
        uart_get_parity(UART_PORT, &params->parity) != ESP_OK) {
        return false;
    }
    switch (bits) {
    case UART_DATA_5_BITS: params->data_bits = 5; break;
    case UART_DATA_6_BITS: params->data_bits = 6; break;
    case UART_DATA_7_BITS: params->data_bits = 7; break;
    case UART_DATA_8_BITS: params->data_bits = 8; break;
    default: return false;
    }
    if (stop != UART_STOP_BITS_1 && stop != UART_STOP_BITS_2) {
        return false;
    }
    params->stop_bits = stop == UART_STOP_BITS_2 ? 2 : 1;
    return true;
}

/* 只读快照:在 uart 锁内取,避免与 apply 的 driver delete/install 并发。 */
bool app_uart_get_status(app_uart_status_t *out)
{
    if (out == NULL) {
        return false;
    }
    memset(out, 0, sizeof(*out));
    if (!app_uart_lock(pdMS_TO_TICKS(100))) {
        return false;
    }
    out->driver_installed = s_uart.driver_installed;
    out->active_valid = out->driver_installed && read_driver_params(&out->active);
    out->rx_sequence = s_uart.rx_sequence;
    out->tx_sequence = s_uart.tx_sequence;
    out->last_bytes_sent = s_uart.last_bytes_sent;
    out->last_send_at_ms = s_uart.last_send_at_ms;
    app_copy_string(out->last_apply_error, sizeof(out->last_apply_error),
                    s_uart.last_apply_error);
    app_copy_string(out->last_tx_encoding, sizeof(out->last_tx_encoding),
                    s_uart.last_tx_encoding);
    app_copy_string(out->last_tx_preview, sizeof(out->last_tx_preview),
                    s_uart.last_tx_preview);
    app_uart_unlock();
    return true;
}

static void app_uart_build_preview_text(char *buffer, size_t buffer_size,
                                        const uint8_t *payload, size_t payload_len)
{
    static const char *hex = "0123456789ABCDEF";
    size_t index;
    size_t offset = 0;

    if (buffer == NULL || buffer_size == 0) {
        return;
    }

    buffer[0] = '\0';
    if (payload == NULL || payload_len == 0) {
        return;
    }

    for (index = 0; index < payload_len && offset + 1 < buffer_size; index++) {
        unsigned char value = payload[index];

        if (isprint(value) && value != '\\') {
            buffer[offset++] = (char)value;
            continue;
        }
        if (offset + 4 >= buffer_size) {
            break;
        }
        buffer[offset++] = '\\';
        buffer[offset++] = 'x';
        buffer[offset++] = hex[(value >> 4) & 0x0F];
        buffer[offset++] = hex[value & 0x0F];
    }

    buffer[offset] = '\0';
}

static void app_uart_record_send(const char *encoding, const char *data,
                                 const uint8_t *payload, size_t payload_len,
                                 unsigned written)
{
    s_uart.tx_sequence += 1;
    s_uart.last_bytes_sent = written;
    s_uart.last_send_at_ms = esp_timer_get_time() / 1000;
    app_copy_string(s_uart.last_tx_encoding, sizeof(s_uart.last_tx_encoding),
                    encoding != NULL ? encoding : "plain");
    app_copy_string(s_uart.last_tx_data, sizeof(s_uart.last_tx_data),
                    data != NULL ? data : "");
    app_uart_build_preview_text(s_uart.last_tx_preview, sizeof(s_uart.last_tx_preview),
                                payload, payload_len);
    app_format_hex_bytes(payload, payload_len,
                         s_uart.last_tx_hex, sizeof(s_uart.last_tx_hex), ' ');
}

bool app_uart_lock(TickType_t wait_ticks)
{
    if (s_uart_op_mutex == NULL) {
        return true;
    }
    return xSemaphoreTakeRecursive(s_uart_op_mutex, wait_ticks) == pdTRUE;
}

void app_uart_unlock(void)
{
    if (s_uart_op_mutex != NULL) {
        xSemaphoreGiveRecursive(s_uart_op_mutex);
    }
}

static uart_word_length_t app_uart_data_bits_to_enum(uint8_t data_bits)
{
    switch (data_bits) {
    case 5:
        return UART_DATA_5_BITS;
    case 6:
        return UART_DATA_6_BITS;
    case 7:
        return UART_DATA_7_BITS;
    case 8:
    default:
        return UART_DATA_8_BITS;
    }
}

static uart_stop_bits_t app_uart_stop_bits_to_enum(uint8_t stop_bits)
{
    return stop_bits == 2 ? UART_STOP_BITS_2 : UART_STOP_BITS_1;
}

static bool app_uart_parse_hex_bytes(const char *text, uint8_t *out, size_t out_size, size_t *out_len)
{
    size_t count = 0;
    int high_nibble = -1;

    while (*text != '\0') {
        unsigned char ch = (unsigned char)*text++;
        int value;

        if (isspace(ch) || ch == ',' || ch == ';' || ch == '-') {
            continue;
        }
        if (ch >= '0' && ch <= '9') {
            value = ch - '0';
        } else if (ch >= 'a' && ch <= 'f') {
            value = ch - 'a' + 10;
        } else if (ch >= 'A' && ch <= 'F') {
            value = ch - 'A' + 10;
        } else {
            return false;
        }

        if (high_nibble < 0) {
            high_nibble = value;
            continue;
        }

        if (count >= out_size) {
            return false;
        }
        out[count++] = (uint8_t)((high_nibble << 4) | value);
        high_nibble = -1;
    }

    if (high_nibble >= 0) {
        return false;
    }

    if (out_len != NULL) {
        *out_len = count;
    }
    return true;
}

static bool app_uart_prepare_payload(const char *data, const char *encoding,
                                     uint8_t *tx_bytes, size_t tx_bytes_size,
                                     const uint8_t **payload, size_t *payload_len)
{
    if (data == NULL || payload == NULL || payload_len == NULL) {
        return false;
    }

    if (strcmp(encoding, "hex") == 0) {
        if (!app_uart_parse_hex_bytes(data, tx_bytes, tx_bytes_size, payload_len) || *payload_len == 0) {
            return false;
        }
        *payload = tx_bytes;
        return true;
    }

    *payload = (const uint8_t *)data;
    *payload_len = strlen(data);
    return *payload_len > 0;
}

static esp_err_t app_uart_send_payload(const char *encoding, const char *data,
                                       const uint8_t *payload, size_t payload_len,
                                       unsigned *bytes_sent, bool command)
{
    int written;

    if (!s_uart.driver_installed) {
        return ESP_ERR_INVALID_STATE;
    }
    if (!app_uart_lock(pdMS_TO_TICKS(200))) {
        return ESP_ERR_TIMEOUT;
    }
    /* 等待串口锁时路由可能切换，交给驱动前再判一次。 */
    if (command ? !data_pipe_uart_command_allowed() : !data_pipe_uart_dispatch_current()) {
        app_uart_unlock();
        return ESP_ERR_NOT_ALLOWED;
    }
    /* 1.3-76:TX ring 余量不足时直接返回可重试错误,不阻塞 data_pipe 任务。
     * 官方 UART 文档:tx_buffer_size>0 时 write 只负责拷入 ring,ISR 搬 FIFO;
     * 这里先看 free_size,避免 uart_write_bytes 在 ring 满时阻塞。 */
    {
        size_t tx_free = 0;

        if (uart_get_tx_buffer_free_size(UART_PORT, &tx_free) != ESP_OK) {
            app_uart_unlock();
            return command ? ESP_ERR_NO_MEM : ESP_FAIL;
        }
        if (tx_free < payload_len) {
            app_uart_unlock();
            return ESP_ERR_NO_MEM;
        }
    }
    written = uart_write_bytes(UART_PORT, payload, payload_len);
    app_uart_unlock();
    if (written < 0) {
        return ESP_FAIL;
    }

    app_uart_record_send(encoding, data, payload, payload_len, (unsigned)written);
    if (bytes_sent != NULL) {
        *bytes_sent = (unsigned)written;
    }
    return ESP_OK;
}

void app_uart_init(void)
{
    /* 静态创建不会失败,锁在启动单线程期就绪 */
    s_uart_op_mutex = xSemaphoreCreateRecursiveMutexStatic(&s_uart_op_mutex_buf);
    data_pipe_set_uart_rx_cutover(app_uart1_rx_cutover);
}

void app_uart_build_frame(char *buffer, size_t buffer_size,
                          uint8_t data_bits, uart_parity_t parity, uint8_t stop_bits)
{
    char parity_char = 'N';

    if (buffer == NULL || buffer_size == 0) {
        return;
    }

    switch (parity) {
    case UART_PARITY_EVEN:
        parity_char = 'E';
        break;
    case UART_PARITY_ODD:
        parity_char = 'O';
        break;
    case UART_PARITY_DISABLE:
    default:
        parity_char = 'N';
        break;
    }

    snprintf(buffer, buffer_size, "%u%c%u", (unsigned)data_bits, parity_char, (unsigned)stop_bits);
}

uart_parity_t app_uart_parity_from_string(const char *value)
{
    if (strcmp(value, "even") == 0 || strcmp(value, "8E1") == 0) {
        return UART_PARITY_EVEN;
    }
    if (strcmp(value, "odd") == 0 || strcmp(value, "8O1") == 0) {
        return UART_PARITY_ODD;
    }
    return UART_PARITY_DISABLE;
}

void app_uart_reset_runtime_state(void)
{
    app_uart_set_apply_error("");
}

/* TX ring 按整项归还空间。即使本次是短尾，也可能要等前面的整块
 * 发完。预留两块线速时间和调度余量，正常速率沿用管道的 2 秒下限。 */
static uint32_t app_uart_busy_ms(app_uart_params_t frame)
{
    if (!frame.baudrate) return DATA_PIPE_BUSY_MS;
    unsigned bits = 1u + frame.data_bits + frame.stop_bits + (frame.parity != UART_PARITY_DISABLE);
    uint64_t wire = 2ULL * DATA_PIPE_CHUNK_MAX * bits * 1000u;
    return (uint32_t)((wire + frame.baudrate - 1) / frame.baudrate) + 250u;
}

static esp_err_t app_uart_apply_config_values(uint32_t baudrate, uint8_t data_bits,
                                              uart_parity_t parity, uint8_t stop_bits)
{
    esp_err_t err;
    uart_sclk_t source_clk;
    uart_config_t uart_config;
    int retry;

    source_clk = (baudrate < 4800) ? UART_SCLK_REF_TICK : UART_SCLK_DEFAULT;
    memset(&uart_config, 0, sizeof(uart_config));
    uart_config.baud_rate = (int)baudrate;
    uart_config.data_bits = app_uart_data_bits_to_enum(data_bits);
    uart_config.parity = parity;
    uart_config.stop_bits = app_uart_stop_bits_to_enum(stop_bits);
    uart_config.flow_ctrl = UART_HW_FLOWCTRL_DISABLE;
    uart_config.source_clk = source_clk;

    if (!app_uart_lock(pdMS_TO_TICKS(200))) {
        app_uart_set_apply_error("uart_busy");
        return ESP_ERR_TIMEOUT;
    }

    uart_driver_delete(UART_PORT);
    s_uart.driver_installed = false;
    vTaskDelay(pdMS_TO_TICKS(20));

    app_uart_set_apply_error("uart_apply_failed");

    for (retry = 0; retry < 2; retry++) {
        if (s_uart.driver_installed) {
            uart_driver_delete(UART_PORT);
            s_uart.driver_installed = false;
        }
        if (retry > 0) {
            vTaskDelay(pdMS_TO_TICKS(20));
        }

        err = uart_param_config(UART_PORT, &uart_config);
        if (err != ESP_OK) {
            app_uart_set_apply_error("uart_param_config_failed");
            ESP_LOGE(TAG, "uart_param_config failed: %s", esp_err_to_name(err));
            continue;
        }

        gpio_reset_pin(app_uart_rx_gpio());
        gpio_reset_pin(app_uart_tx_gpio());
        gpio_pullup_en(app_uart_rx_gpio());
        gpio_pulldown_dis(app_uart_rx_gpio());

        err = uart_set_pin(UART_PORT, app_uart_tx_gpio(), app_uart_rx_gpio(),
                           UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE);
        if (err != ESP_OK) {
            app_uart_set_apply_error("uart_set_pin_failed");
            ESP_LOGE(TAG, "uart_set_pin failed: %s", esp_err_to_name(err));
            continue;
        }
        /* uart_set_pin (via gpio_matrix_input) only enables input but does not
         * set pull-up. Re-enable pull-up after pin assignment so the RX line
         * is not left floating. */
        gpio_pullup_en(app_uart_rx_gpio());
        gpio_pulldown_dis(app_uart_rx_gpio());

        /* CONFIG_UART_ISR_IN_IRAM=y 时 ISR 必须驻留 IRAM;显式带上 flag,
         * 否则驱动会打印 "flag not set ... flag updated" 警告 */
        err = uart_driver_install(UART_PORT, UART_RX_BUFFER_SIZE * 2, UART_DRV_TX_BUF_SIZE, 0, NULL,
                                  ESP_INTR_FLAG_IRAM);
        if (err != ESP_OK) {
            app_uart_set_apply_error("uart_driver_install_failed");
            ESP_LOGE(TAG, "uart_driver_install failed: %s", esp_err_to_name(err));
            continue;
        }

        s_uart.driver_installed = true;
        app_uart_params_t active;
        if (!read_driver_params(&active) || !active.baudrate) {
            active = (app_uart_params_t){
                .baudrate = baudrate, .data_bits = data_bits, .parity = parity, .stop_bits = stop_bits,
            };
        }
        data_pipe_set_uart_busy_ms(app_uart_busy_ms(active));
        app_uart_set_apply_error("");
        uart_flush_input(UART_PORT);
        s_old_bytes = 0;
        s_rx_generation = data_pipe_input_snapshot(DATA_PORT_UART1).generation;
        app_uart1_rx_task_start_once();
        app_uart_unlock();
        return ESP_OK;
    }

    app_uart_unlock();
    return err;
}

app_uart_params_t app_uart_saved_params(void)
{
    app_config_lock();
    app_uart_params_t params = {
        .baudrate = s_config.uart_baudrate,
        .data_bits = s_config.uart_data_bits,
        .stop_bits = s_config.uart_stop_bits,
        .parity = (uart_parity_t)s_config.uart_parity_mode,
    };
    app_config_unlock();
    return params;
}

esp_err_t app_uart_apply_config(void)
{
    app_uart_params_t saved = app_uart_saved_params();
    return app_uart_apply_config_values(saved.baudrate, saved.data_bits, saved.parity, saved.stop_bits);
}

esp_err_t app_uart_send_data(const char *encoding, const char *data, unsigned *bytes_sent)
{
    uint8_t tx_bytes[UART_TX_BUFFER_SIZE / 2];
    const uint8_t *payload = NULL;
    size_t payload_len = 0;

    if (!app_uart_prepare_payload(data, encoding != NULL ? encoding : "plain",
                                  tx_bytes, sizeof(tx_bytes), &payload, &payload_len)) {
        return ESP_ERR_INVALID_ARG;
    }

    return app_uart_send_payload(encoding != NULL ? encoding : "plain",
                                 data != NULL ? data : "",
                                 payload, payload_len, bytes_sent, true);
}

/* ---------------------------------------------------------------------------
 * 数据面:按长度发送原始字节(二进制安全,不经 strlen)
 * 供 data_pipe 的 UART 端口使用(见 data_pipe.h)
 * ------------------------------------------------------------------------- */
esp_err_t app_uart_send_bytes(const uint8_t *data, size_t len, unsigned *bytes_sent)
{
    char preview[UART_TX_PREVIEW_SIZE];
    size_t preview_len;

    if (data == NULL || len == 0) {
        return ESP_ERR_INVALID_ARG;
    }
    /* preview 只用于日志/调试台显示;payload 传原始字节,hex 记录完整 */
    preview_len = (len < sizeof(preview) - 1) ? len : sizeof(preview) - 1;
    memcpy(preview, data, preview_len);
    preview[preview_len] = '\0';

    return app_uart_send_payload("plain", preview, data, len, bytes_sent, false);
}

size_t app_uart_dataplane_write(const uint8_t *data, size_t len, void *ctx)
{
    unsigned sent = 0;

    (void)ctx;
    esp_err_t err = app_uart_send_bytes(data, len, &sent);
    /* 两条路径都发生在调用驱动写入之前。命令 uart.send 保持同步单次写。 */
    if (err == ESP_ERR_NO_MEM || err == ESP_ERR_TIMEOUT) {
        return DATA_PIPE_WRITE_BUSY;
    }
    return err == ESP_OK ? sent : 0;
}

