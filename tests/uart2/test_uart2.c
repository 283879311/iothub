#include <assert.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cmd_v1.h"
#include "cmd_uart2.h"
#include "cmd_error.h"
#include "cmd_net_adapter.h"
#include "driver/uart.h"
#include "mcu01_peer.h"

#define BLE APP_CMD_SOURCE_BLE
#define CLOUD APP_CMD_SOURCE_MQTT
#define GET cJSON_GetObjectItemCaseSensitive
#define EX "uart2.exchange"
#define ST "uart2.status"
#define PING "{\"op\":1,\"hex\":\"00a55Aff\"}"
#define NO_NET(name) bool name(const app_cmd_context_t *c, const cJSON *p, cJSON **r, const char **e) \
    { (void)c; (void)p; (void)r; (void)e; abort(); }
NO_NET(app_cmd_net_tryconnect_adapter)
NO_NET(app_cmd_net_apply_adapter)
NO_NET(app_cmd_net_cancel_adapter)

esp_err_t app_cmd_execute_method(const app_cmd_context_t *ctx, const char *m, const cJSON *params,
                                 cJSON **result, app_cmd_result_t *out, const char **error)
{
    cJSON *resp = NULL;
    const char *err = NULL;
    assert(app_cmd_ctx_valid(ctx));
    if (0) {
#include "branch.inc"
    } else { abort(); }
    out->handled = true;
    *result = resp;
    *error = err;
    return err ? ESP_FAIL : ESP_OK;
}

static int installs, deletes, writes;
static uint8_t rx[256], previous[40];
static unsigned count, pos, prev_size;
static int64_t now;
static enum { OK, FAIL_PIN, NO_PEER, CORRUPT, NOISY, SHORT, LATE, READ_ERR, STALE, HOLD } mode;
static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed = PTHREAD_COND_INITIALIZER;
static int held;
int64_t esp_timer_get_time(void) { return now; }
esp_err_t uart_driver_install(int p, int n, int tx, int q, void *queue, int flags)
{
    assert(p == 2 && n == 256 && tx == 0 && q == 0 && !queue && flags == ESP_INTR_FLAG_IRAM);
    ++installs;
    return ESP_OK;
}
esp_err_t uart_param_config(int p, const uart_config_t *c)
{
    assert(p == 2 && c->baud_rate == 9600 && c->data_bits == UART_DATA_8_BITS &&
           c->stop_bits == UART_STOP_BITS_1 && c->parity == UART_PARITY_DISABLE);
    return ESP_OK;
}
esp_err_t uart_driver_delete(int p) { assert(p == 2); ++deletes; return ESP_OK; }
esp_err_t uart_set_pin(int p, int tx, int r, int rts, int cts)
{
    assert(p == 2 && tx == 25 && r == 26 && rts == -1 && cts == -1);
    return mode == FAIL_PIN ? ESP_FAIL : ESP_OK;
}
esp_err_t uart_flush_input(int p) { assert(p == 2); pos = count = 0; return ESP_OK; }
void mcu01_putchar(unsigned char b) { assert(count < sizeof(rx)); rx[count++] = b; }

int uart_tx_chars(int p, const char *bytes, uint32_t len)
{
    assert(p == 2 && len >= 7 && len <= 39);
    ++writes;
    if (mode == SHORT) return len - 1;
    if (mode == NO_PEER) return len;
    if (mode == HOLD) {
        pthread_mutex_lock(&gate);
        held = 1;
        pthread_cond_broadcast(&changed);
        while (held == 1) pthread_cond_wait(&changed, &gate);
        pthread_mutex_unlock(&gate);
    }
    if (mode == STALE || mode == NOISY) {
        assert(prev_size);
        for (unsigned i=0; i<prev_size; ++i) mcu01_putchar(previous[i]);
        if (mode == STALE) return len;
    }
    if (mode == NOISY) {
        mcu01_putchar(0x11);
        for (unsigned i=0; i<len; ++i) mcu01_putchar((uint8_t)bytes[i]);
    }
    unsigned at = count;
    for (unsigned i=0; i<len; ++i) mcu01_feed((uint8_t)bytes[i]);
    assert(count >= at + 8);
    prev_size = count - at;
    memcpy(previous, rx + at, prev_size);
    if (mode == CORRUPT || mode == NOISY) rx[count-1] ^= 1;
    if (mode == NOISY)
        for (unsigned i=0; i<prev_size; ++i) mcu01_putchar(previous[i]);
    return len;
}

int uart_read_bytes(int p, void *out, uint32_t n, uint32_t ticks)
{
    assert(p == 2 && n == 1 && ticks == 1);
    if (mode == READ_ERR) return -1;
    if (pos == count) { now += 10000; return 0; }
    now += (mode == LATE && pos + 1 == count) ? 250000 : 1100;
    *(uint8_t *)out = rx[pos++];
    return 1;
}

static cJSON *call(int src, int auth, const char *cmd, const char *json, const char *expect)
{
    app_cmd_context_t ctx = app_cmd_ctx_entry(src);
    if (auth) ctx.auth_level = APP_CMD_AUTH_LOCAL_TOKEN;
    cJSON *r = NULL, *args = cJSON_Parse(json);
    assert(args);
    app_cmd_result_t out;
    const char *err = NULL;
    bool ok = app_cmd_v1_execute(&ctx, cmd, args, &r, &out, &err);
    cJSON_Delete(args);
    assert(!out.reboot_after_response && !out.changed_any);
    if (expect) assert(!ok && !r && err && !strcmp(app_cmd_v1_error_code(err),expect));
    else assert(ok && r && !err);
    return r;
}

static void success(int src, const char *req, const char *hex)
{
    cJSON *r = call(src,1,EX,req,NULL);
    assert(!strcmp(GET(r,"hex")->valuestring,hex) &&
           GET(r,"bytes")->valueint == (int)strlen(hex)/2 && GET(r,"elapsed_ms")->valueint < 250);
    cJSON_Delete(r);
}
static void *overlap(void *unused)
{
    (void)unused;
    success(CLOUD, PING, "00A55AFF");
    return NULL;
}
int main(void)
{
    cJSON *r = call(CLOUD,1,ST,"{}",NULL);
    assert(cJSON_IsFalse(GET(r,"driver_installed")) && GET(r,"peer_status")->valueint == -1);
    cJSON_Delete(r);
    call(BLE,0,EX,PING,"forbidden");
    call(CLOUD,0,ST,"{}","forbidden");
    call(BLE,1,ST,PING,"invalid_argument");
    const char *invalid[] = {"{}", "{\"op\":1.5}", "{\"op\":128}", "{\"op\":0}",
        "{\"op\":1,\"hex\":\"f\"}", "{\"op\":1,\"hex\":\"ZZ\"}", "{\"op\":1,\"hex\":2}",
        "{\"op\":1,\"op\":2}", "{\"op\":1,\"extra\":0}",
        "{\"op\":1,\"hex\":\"0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF00\"}"};
    for (unsigned i=0; i<sizeof(invalid)/sizeof(*invalid); ++i)
        call(BLE,1,EX,invalid[i],"invalid_argument");
    assert(!installs && !writes);
    mode = FAIL_PIN;
    call(BLE,1,EX,PING,"uart2_io");
    assert(installs == 1 && deletes == 1 && !writes);
    mode = OK;
    success(BLE,PING,"00A55AFF");
    success(CLOUD,"{\"op\":2}","0100");
    success(CLOUD,"{\"op\":1}","");
    success(BLE,"{\"op\":1,\"hex\":\"0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF\"}",
            "0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF");
    call(BLE,1,EX,"{\"op\":3}","uart2_rejected");
    r = call(CLOUD,1,ST,"{}",NULL);
    assert(GET(r,"peer_status")->valueint == 1 && GET(r,"rejected")->valueint == 1);
    cJSON_Delete(r);
    puts("PASS MCU-01 authenticated BLE/MQTT dispatch, lazy init, peer echo, version and NAK");
    mode = STALE; call(CLOUD,1,EX,PING,"uart2_timeout");
    mode = NOISY; success(BLE,PING,"00A55AFF");
    mode = CORRUPT; call(BLE,1,EX,PING,"uart2_crc");
    mode = SHORT; call(CLOUD,1,EX,PING,"uart2_io");
    mode = READ_ERR; call(CLOUD,1,EX,PING,"uart2_io");
    mode = LATE; call(CLOUD,1,EX,PING,"uart2_timeout");
    mode = NO_PEER;
    int64_t start = now;
    call(BLE,1,EX,PING,"uart2_timeout");
    assert(now - start == 250000 && writes == 12);
    puts("PASS MCU-01 stale reply, echo, bad CRC, late/missing reply, short TX, RX error and no replay");
    mode = HOLD;
    pthread_t worker;
    assert(!pthread_create(&worker,NULL,overlap,NULL));
    pthread_mutex_lock(&gate);
    while (!held) pthread_cond_wait(&changed,&gate);
    call(BLE,1,EX,PING,"uart2_busy");
    call(BLE,1,ST,"{}","uart2_busy");
    assert(writes == 13);
    held = 2;
    pthread_cond_broadcast(&changed);
    pthread_mutex_unlock(&gate);
    assert(!pthread_join(worker,NULL));
    r = call(BLE,1,ST,"{}",NULL);
    assert(GET(r,"sent")->valueint == 12 && GET(r,"replies")->valueint == 6);
    assert(GET(r,"io_errors")->valueint == 3 && GET(r,"timeouts")->valueint == 3);
    assert(GET(r,"crc_errors")->valueint == 2 && !*GET(r,"last_error")->valuestring);
    assert(installs == 2 && deletes == 1);
    cJSON_Delete(r);
    puts("PASS MCU-01 concurrent exclusion, recovery and counters");
    return 0;
}
