#include "cmd_uart2.h"
#include <stdatomic.h>
#include <stdint.h>
#include <string.h>
#include "constants.h"
#include "esp_timer.h"

#define U2_PORT UART_NUM_2
#define U2_TX 25
#define U2_RX 26
#define U2_BAUD 9600
#define U2_MAX 32u
#define U2_WAIT_MS 250
#define U2_FREE(pin) ((pin) != U2_TX && (pin) != U2_RX)
_Static_assert(U2_FREE(RELAY_DEFAULT_GPIO) && U2_FREE(LED_DEFAULT_GPIO) &&
               U2_FREE(INPUT_DEFAULT_GPIO) && U2_FREE(UART_TX_GPIO) &&
               U2_FREE(UART_RX_GPIO), "UART2 GPIO conflict");
#if defined(CONFIG_ESP_CONSOLE_UART_NUM) && CONFIG_ESP_CONSOLE_UART_NUM == 2
#error "UART2 is reserved for the MCU link"
#endif

/* BLE and MQTT can enter concurrently. Only the winner may install, read
 * or write. A competing command never waits behind the serial deadline. */
static atomic_flag owner = ATOMIC_FLAG_INIT;
static struct {
    bool installed;
    uint16_t seq;
    uint32_t sent, replies, timeouts, bad_crc, rejected, io_errors;
    int peer_status;
    const char *last_error;
} link2 = { .peer_status = -1 };

static bool ensure_driver(void)
{
    if (link2.installed) return true;
    const uart_config_t cfg = {
        .baud_rate = U2_BAUD, .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE, .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE, .source_clk = UART_SCLK_DEFAULT,
    };
    int flags = 0;
#if CONFIG_UART_ISR_IN_IRAM
    flags = ESP_INTR_FLAG_IRAM;
#endif
    if (uart_driver_install(U2_PORT, 256, 0, 0, NULL, flags) != ESP_OK) return false;
    if (uart_param_config(U2_PORT, &cfg) != ESP_OK ||
        uart_set_pin(U2_PORT, U2_TX, U2_RX, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE) != ESP_OK) {
        uart_driver_delete(U2_PORT);
        return false;
    }
    gpio_pullup_en(U2_RX);
    gpio_pulldown_dis(U2_RX);
    link2.installed = true;
    return true;
}

static uint8_t crc8(const uint8_t *data, size_t n)
{
    uint8_t crc = 0;
    while (n--) {
        crc ^= *data++;
        for (int b = 0; b < 8; ++b)
            crc = (uint8_t)((crc << 1) ^ ((crc & 0x80) ? 7 : 0));
    }
    return crc;
}

static int digit(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    return -1;
}

/* Request A5 5A seqLE op len data crc. Reply swaps magic and prepends
 * a status byte to data. CRC-8 covers seq through the last body byte. */
static bool parse_request(const cJSON *args, uint8_t *f)
{
    const cJSON *op = cJSON_GetObjectItemCaseSensitive(args, "op");
    const cJSON *hex = cJSON_GetObjectItemCaseSensitive(args, "hex");
    if (!cJSON_IsNumber(op) || op->valueint < 1 || op->valueint > 127 ||
        op->valuedouble != op->valueint || (hex && !cJSON_IsString(hex)) ||
        cJSON_GetArraySize(args) != (hex ? 2 : 1)) return false;
    const char *s = hex ? hex->valuestring : "";
    size_t len = strlen(s);
    if ((len & 1) || len > 2 * U2_MAX) return false;
    f[4] = (uint8_t)op->valueint;
    f[5] = (uint8_t)(len / 2);
    for (size_t i = 0; i < len; i += 2) {
        int hi = digit(s[i]), lo = digit(s[i + 1]);
        if (hi < 0 || lo < 0) return false;
        f[6 + i / 2] = (uint8_t)((hi << 4) | lo);
    }
    return true;
}

static const char *reply(cJSON *r, const uint8_t *f, unsigned ms)
{
    static const char hex[] = "0123456789ABCDEF";
    char text[2 * U2_MAX + 1];
    link2.peer_status = f[6];
    if (f[6] != 0) {
        ++link2.rejected;
        return "uart2_rejected";
    }
    ++link2.replies;
    unsigned n = f[5] - 1;
    for (unsigned i = 0; i < n; ++i) {
        text[2*i] = hex[f[7+i] >> 4];
        text[2*i+1] = hex[f[7+i] & 15];
    }
    text[2*n] = 0;
    if (!cJSON_AddNumberToObject(r, "seq", link2.seq) ||
        !cJSON_AddNumberToObject(r, "op", f[4]) ||
        !cJSON_AddStringToObject(r, "hex", text) ||
        !cJSON_AddNumberToObject(r, "bytes", n) ||
        !cJSON_AddNumberToObject(r, "elapsed_ms", ms)) return "internal_error";
    return NULL;
}

static const char *receive(cJSON *r, const uint8_t *tx, int64_t start)
{
    uint8_t buf[8 + U2_MAX];
    size_t used = 0;
    bool corrupt = false;
    const int64_t deadline = start + 1000 * U2_WAIT_MS;
    while (esp_timer_get_time() < deadline) {
        int n = uart_read_bytes(U2_PORT, buf + used, 1, 1);
        if (n < 0) return "uart2_io";
        int64_t now = esp_timer_get_time();
        if (now >= deadline) break;
        if (!n) continue;
        ++used;
        /* Slide past noise, request echoes, other transactions and bad CRCs.
         * A partial candidate is always shorter than sizeof(buf). */
        while (used) {
            bool ack = buf[0] == 0x5A;
            if (ack || buf[0] == 0xA5) {
                if (used == 1) break;
                if (buf[1] == (ack ? 0xA5 : 0x5A)) {
                    if (used < 6) break;
                    if (buf[5] >= (unsigned)ack && buf[5] <= U2_MAX + (unsigned)ack) {
                        size_t frame = 7u + buf[5];
                        if (used < frame) break;
                        bool match = ack && !memcmp(buf + 2, tx + 2, 3);
                        if (crc8(buf + 2, frame - 3) == buf[frame - 1]) {
                            if (match) return reply(r, buf, (unsigned)((now - start) / 1000));
                            /* Skip complete echoes/stale frames, including embedded magic. */
                            used -= frame;
                            memmove(buf, buf + frame, used);
                            continue;
                        }
                        if (match) {
                            ++link2.bad_crc;
                            corrupt = true;
                        }
                    }
                }
            }
            --used;
            memmove(buf, buf + 1, used);
        }
    }
    if (corrupt) return "uart2_crc";
    ++link2.timeouts;
    return "uart2_timeout";
}

static const char *exchange(uint8_t *tx, cJSON *r)
{
    link2.peer_status = -1;
    if (!ensure_driver() || uart_flush_input(U2_PORT) != ESP_OK) return "uart2_io";
    if (++link2.seq == 0) ++link2.seq;
    tx[0] = 0xA5;
    tx[1] = 0x5A;
    tx[2] = (uint8_t)link2.seq;
    tx[3] = (uint8_t)(link2.seq >> 8);
    unsigned n = 7u + tx[5];
    tx[n - 1] = crc8(tx + 2, n - 3);
    int64_t start = esp_timer_get_time();
    /* No TX ring. A short FIFO write is ambiguous and must not be replayed. */
    if (uart_tx_chars(U2_PORT, (const char *)tx, n) != (int)n) return "uart2_io";
    ++link2.sent;
    return receive(r, tx, start);
}

static bool status(cJSON *r)
{
    return cJSON_AddBoolToObject(r, "driver_installed", link2.installed) &&
           cJSON_AddNumberToObject(r, "tx_pin", U2_TX) &&
           cJSON_AddNumberToObject(r, "rx_pin", U2_RX) &&
           cJSON_AddNumberToObject(r, "baudrate", U2_BAUD) &&
           cJSON_AddStringToObject(r, "frame", "8N1") &&
           cJSON_AddNumberToObject(r, "seq", link2.seq) &&
           cJSON_AddNumberToObject(r, "sent", link2.sent) &&
           cJSON_AddNumberToObject(r, "replies", link2.replies) &&
           cJSON_AddNumberToObject(r, "timeouts", link2.timeouts) &&
           cJSON_AddNumberToObject(r, "crc_errors", link2.bad_crc) &&
           cJSON_AddNumberToObject(r, "rejected", link2.rejected) &&
           cJSON_AddNumberToObject(r, "io_errors", link2.io_errors) &&
           cJSON_AddNumberToObject(r, "peer_status", link2.peer_status) &&
           cJSON_AddStringToObject(r, "last_error", link2.last_error ? link2.last_error : "");
}

const char *app_cmd_uart2(const app_cmd_context_t *ctx, const char *method,
                          const cJSON *args, cJSON **result)
{
    if (!ctx || ctx->exec_env != APP_CMD_EXEC_ENTRY ||
        (ctx->source != APP_CMD_SOURCE_BLE && ctx->source != APP_CMD_SOURCE_MQTT) ||
        ctx->auth_level != APP_CMD_AUTH_LOCAL_TOKEN) return "forbidden";
    bool query = !strcmp(method, "uart2.status");
    uint8_t tx[7 + U2_MAX];
    if (!query && strcmp(method, "uart2.exchange")) return "unknown_command";
    if (!cJSON_IsObject(args) || (query ? args->child != NULL : !parse_request(args, tx)))
        return "invalid_argument";
    if (atomic_flag_test_and_set(&owner)) return "uart2_busy";
    cJSON *r = cJSON_CreateObject();
    const char *err = NULL;
    if (!r) {
        err = "internal_error";
    } else if (query) {
        if (!status(r)) err = "internal_error";
    } else {
        err = exchange(tx, r);
        if (err && !strcmp(err, "uart2_io")) ++link2.io_errors;
        link2.last_error = err;
    }
    atomic_flag_clear(&owner);
    if (err) cJSON_Delete(r);
    else *result = r;
    return err;
}
