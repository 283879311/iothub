#include "adapters.h"

static void begin(void)
{
    pthread_mutexattr_t attr;
    assert(!pthread_mutexattr_init(&attr));
    assert(!pthread_mutexattr_settype(&attr, PTHREAD_MUTEX_RECURSIVE));
    assert(!pthread_mutex_init(&lock, &attr));
    assert(!pthread_mutexattr_destroy(&attr));
    strcpy(s_data_down_topic, "test/down");
    strcpy(s_data_up_topic, "test/up");
    s_config.uart_baudrate = 115200;
    s_config.uart_data_bits = 8;
    s_config.uart_stop_bits = 1;
    app_uart_init();
    assert(app_uart_apply_config() == ESP_OK);
    assert(data_pipe_init() == ESP_OK);
    assert(app_ble_dataplane_start() == ESP_OK);
    assert(data_pipe_register_port(UART, app_uart_dataplane_write, NULL) == ESP_OK);
    s_dp_sender = &sender_pending;
    assert(data_pipe_register_port(MQTT, app_mqtt_dataplane_write, s_dp_sender) == ESP_OK);
    data_pipe_set_enabled(true);
}

static uint8_t payload[3][600];

static void *consume(void *arg)
{
    pipe_task(arg);
    return NULL;
}
static void drain(void)
{
    pthread_t worker;
    assert(!pthread_create(&worker, NULL, consume, NULL));
    assert(!pthread_join(worker, NULL));
    assert(app_mqtt_dp_flush(true) == DP_SENT);
}
static void clear_output(void)
{
    for (int i = 0; i < 3; i++) output[i].n = 0;
}
static void expect(unsigned port, const uint8_t *bytes, size_t n)
{
    assert(output[port].n == n);
    if (n) assert(!memcmp(output[port].buf, bytes, n));
}
static void fragment(const char *topic, const void *data, int len, int offset, int total)
{
    event_t event = {s_mqtt.client, topic, data, topic ? (int)strlen(topic) : 0,
                     len, offset, total, 9, false};
    app_mqtt_receive_data(&event);
}
static void publish(const char *topic, const void *data, int n)
{
    for (int i = 0; i < n; i += 512) {
        fragment(i ? NULL : topic, (const uint8_t *)data + i, n-i > 512 ? 512 : n-i, i, n);
    }
}
static void set_config(const char *patch, bool use_rpc, bool reboot)
{
    char json[512];
    snprintf(json, sizeof(json), "{\"id\":5,\"version\":\"1.0\",\"cmd\":\"config.set\","
             "\"args\":{\"patch\":%s}}", patch);
    if (use_rpc) {
        unsigned before = reboots;
        published = false;
        publish(tb ? APP_MQTT_TB_RPC_PREFIX "5" : APP_MQTT_CUSTOM_RPC, json, strlen(json));
        assert(published && cJSON_IsTrue(GET(reply, "ok")));
        assert(cJSON_IsTrue(GET(GET(reply, "data"), "restart_required")) == reboot);
        assert(reboots == before + reboot);
        cJSON_Delete(reply);
        reply = NULL;
    } else {
        app_cmd_context_t ctx = app_cmd_ctx_entry(APP_CMD_SOURCE_BLE);
        ctx.auth_level = APP_CMD_AUTH_LOCAL_TOKEN;
        app_cmd_result_t result;
        const char *err = NULL;
        cJSON *req = cJSON_Parse(json), *res = NULL;
        assert(app_cmd_v1_execute(&ctx, "config.set", GET(req, "args"), &res, &result, &err));
        assert(result.reboot_after_response == reboot);
        cJSON_Delete(req);
        cJSON_Delete(res);
    }
}
static void routes(unsigned u, unsigned b, unsigned m)
{
    char patch[128];
    snprintf(patch, sizeof(patch), "{\"data_route_uart1\":%u,\"data_route_ble\":%u,"
             "\"data_route_mqtt\":%u}", u, b, m);
    set_config(patch, m != 0, false);
    cJSON *r = cJSON_CreateObject();
    assert(app_cmd_add_datapipe(r));
    cJSON *dp = GET(r, "datapipe");
    assert(!cJSON_IsTrue(GET(dp, "loopback")));
    assert(cJSON_Compare(GET(dp, "saved"), GET(dp, "effective"), true));
    assert(cJSON_GetNumberValue(GET(GET(dp, "saved"), "data_route_uart1")) == u);
    assert(cJSON_GetNumberValue(GET(GET(dp, "saved"), "data_route_ble")) == b);
    assert(cJSON_GetNumberValue(GET(GET(dp, "saved"), "data_route_mqtt")) == m);
    assert(stored.data_route_uart1 == u && stored.data_route_ble == b && stored.data_route_mqtt == m);
    cJSON_Delete(r);
}
static void *read_serial(void *arg)
{
    serial_reader = true;
    serial_now = UINT32_MAX - pdMS_TO_TICKS(15);
    rx_task(arg);
    return NULL;
}
static void feed(unsigned source, size_t n)
{
    uint8_t *p = payload[source];
    if (source == UART) {
        pthread_t reader;
        serial_bytes = p;
        serial_left = n;
        assert(!pthread_create(&reader, NULL, read_serial, NULL));
        assert(!pthread_join(reader, NULL) && !serial_left);
    } else if (source == BLE) {
        unsigned size = s_mtu - 3;
        for (size_t i = 0; i < n; i += size)
            app_ble_dataplane_on_write(p+i, n-i > size ? size : n-i);
    } else if (tb) {
        unsigned char encoded[801];
        char json[840];
        EVP_EncodeBlock(encoded, p, n);
        int len = snprintf(json, sizeof(json), "{\"data\":\"%s\"}", encoded);
        publish("v1/devices/me/attributes", json, len);
    } else {
        publish(s_data_down_topic, p, n);
    }
}
static void matrix(void)
{
    size_t sizes[] = {20, 256, 600};
    for (unsigned backend = 0; backend < 2; backend++) {
        tb = backend;
        for (unsigned src = 0; src < 3; src++) {
            for (unsigned dst = 0; dst < 3; dst++) {
                if (src == dst) continue;
                unsigned mask[3] = {0};
                mask[src] = 1u << dst;
                routes(mask[0], mask[1], mask[2]);
                for (int i = 0; i < 3; i++) {
                    s_mtu = src == BLE && i ? 256 : 23;
                    clear_output();
                    feed(src, sizes[i]);
                    drain();
                    for (unsigned j = 0; j < 3; j++)
                        expect(j, payload[src], j == dst ? sizes[i] : 0);
                }
            }
        }
    }
    tb = false;
    clear_output();
    puts("PASS 36 paths (6 directions x 20/256/600 B x 2 backends), including silent destinations");
}

static void *timer(void *arg)
{
    (void)arg;
    assert(app_mqtt_dp_flush(true) == DP_SENT);
    return NULL;
}
static void partial_notify(void)
{
    data_pipe_stats_t before, after;
    routes(2, 0, 0);
    s_mtu = 23;
    notify_budget = 1;
    data_pipe_get_stats(&before);
    clear_output();
    feed(UART, 256);
    drain();
    data_pipe_get_stats(&after);
    expect(BLE, payload[UART], 20);
    printf("notify: accepted %zu B, tx delta %u, drop delta %u\n", output[BLE].n,
           after.tx[BLE]-before.tx[BLE], after.dropped[BLE]-before.dropped[BLE]);
    assert(after.tx[BLE] - before.tx[BLE] == 20);
    assert(after.dropped[BLE] - before.dropped[BLE] == 236);
    notify_budget = -1;
}

static void initial_snapshot(void)
{
    tb = true;
    routes(0, 0, 1);
    clear_output();
    feed(MQTT, 20);
    drain();
    expect(UART, payload[MQTT], 20);
    clear_output();
    app_mqtt_rx_reset(&s_rx);
    unsigned char encoded[32];
    char json[100];
    EVP_EncodeBlock(encoded, payload[MQTT], 20);
    int n = snprintf(json, sizeof(json), "{\"shared\":{\"data\":\"%s\"}}", encoded);
    publish("v1/devices/me/attributes/response/5", json, n);
    drain();
    printf("initial attribute snapshot -> UART %zu B\n", output[UART].n);
    assert(output[UART].n == 0);
    const char *live = "v1/devices/me/attributes";
    n = snprintf(json, sizeof(json), "{\"data\":\"%s\"}", encoded);
    event_t first = {s_mqtt.client, live, json, (int)strlen(live), 10, 0, n, 9, true};
    app_mqtt_receive_data(&first);
    fragment(NULL, json + 10, n - 10, 10, n);
    drain();
    expect(UART, NULL, 0);
    feed(MQTT, 20);
    drain();
    expect(UART, payload[MQTT], 20);
    tb = false;
}

static void switch_and_recover(void)
{
    tb = false;
    clear_output();
    routes(2, 1, 1);
    data_pipe_stats_t a, b;
    data_pipe_get_stats(&a);
    fragment(s_data_down_topic, payload[MQTT], 512, 0, 600);
    feed(UART, 256);
    /* BLE changes routes while the MQTT PUBLISH is incomplete. */
    set_config("{\"data_route_mqtt\":2,\"data_route_uart1\":4}", false, false);
    fragment(NULL, payload[MQTT]+512, 88, 512, 600);
    drain();
    data_pipe_get_stats(&b);
    assert(b.stale_input[MQTT] - a.stale_input[MQTT] == 600);
    assert(b.stale[UART] - a.stale[UART] == 256);
    for (int i = 0; i < 3; i++) expect(i, NULL, 0);

    routes(0, 0, 1);
    fragment(s_data_down_topic, payload[MQTT], 512, 0, 600);
    s_mqtt.connected = false;
    app_mqtt_rx_reset(&s_rx);
    s_mqtt.connected = true;
    fragment(NULL, payload[MQTT]+512, 88, 512, 600);
    feed(MQTT, 20);
    drain();
    expect(UART, payload[MQTT], 20);
    clear_output();

    app_cmd_context_t ctx = app_cmd_ctx_entry(APP_CMD_SOURCE_BLE);
    ctx.channel_epoch = data_pipe_ble_session();
    cJSON *args = cJSON_Parse("{\"enabled\":true}"), *reply_data = NULL;
    assert(!app_cmd_data_loopback(&ctx, args, &reply_data));
    cJSON_Delete(reply_data);
    reply_data = NULL;
    feed(BLE, 20);
    set_config("{\"data_route_uart1\":2,\"data_route_ble\":4}", true, false);
    assert(data_pipe_loopback());
    data_pipe_ble_disconnected();
    assert(!data_pipe_loopback());
    assert(!strcmp(app_cmd_data_loopback(&ctx, args, &reply_data), "guard_rejected"));
    cJSON_Delete(args);
    drain();
    for (int i = 0; i < 3; i++) expect(i, NULL, 0);
    feed(BLE, 20);
    drain();
    expect(MQTT, payload[BLE], 20);
    expect(UART, NULL, 0);
    puts("PASS route change: 600 B mid-assembly rejected, 256 B queued retired; BLE and MQTT recovery");
}

static void congestion(void)
{
    clear_output();
    routes(2, 4, 1);
    s_mtu = 23;
    data_pipe_stats_t a, b;
    data_pipe_get_stats(&a);
    feed(BLE, 100);      /* four writes fit, the fifth is dropped */
    feed(MQTT, 600);
    feed(MQTT, 600);     /* second long message cannot fit in one remaining slot */
    feed(UART, 600);
    drain();
    data_pipe_get_stats(&b);
    assert(b.overrun[MQTT]-a.overrun[MQTT] == 600 && b.overrun[BLE]-a.overrun[BLE] == 20);
    expect(MQTT, payload[BLE], 80);
    expect(UART, payload[MQTT], 600);
    expect(BLE, payload[UART], 600);
    printf("PASS congestion: BLE/MQTT rejected 20/600 B, peak slots %u/%u/%u\n",
           b.queue_peak[UART], b.queue_peak[BLE], b.queue_peak[MQTT]);

    routes(6, 1, 0);
    clear_output();
    tx_space = 0;
    unsigned failed = s_dp_flush_fail_bytes;
    outbox = APP_MQTT_DP_OUTBOX_LIMIT+1;
    feed(BLE, 20);
    feed(UART, 256);
    drain();
    data_pipe_get_stats(&a);
    assert(a.busy_timeout[UART]-b.busy_timeout[UART] == 20);
    /* Local handoff succeeded. Only the asynchronous sender times out. */
    assert(a.busy_timeout[MQTT] == b.busy_timeout[MQTT]);
    assert(a.tx[MQTT] - b.tx[MQTT] == 256 && s_dp_flush_fail_bytes - failed == 256);
    assert(a.dropped[UART]-b.dropped[UART] == 20);
    assert(a.dropped[MQTT] == b.dropped[MQTT]);
    expect(UART, NULL, 0);
    expect(MQTT, NULL, 0);
    expect(BLE, payload[UART], 256);
    clear_output();
    tx_space = 2048;
    outbox = 0;
    feed(BLE, 20);
    feed(UART, 20);
    drain();
    expect(UART, payload[BLE], 20);
    expect(BLE, payload[UART], 20);
    expect(MQTT, payload[UART], 20);
    puts("PASS congested outbox and UART TX, unaffected fan-out and clean recovery");
}

static pthread_barrier_t go;
static void *producer(void *arg)
{
    unsigned src = *(unsigned *)arg;
    pthread_barrier_wait(&go);
    feed(src, 600);
    return NULL;
}

static void concurrent(void)
{
    unsigned sources[] = {UART, BLE, MQTT};
    s_mtu = 256;
    data_pipe_stats_t a, b;
    data_pipe_get_stats(&a);
    assert(!pthread_barrier_init(&go, NULL, 4));
    for (unsigned round = 0; round < 100; round++) {
        tb = (round / 2) % 2;
        unsigned step = round % 2 + 1;
        if (step == 1) routes(2, 4, 1);
        else routes(4, 1, 2);
        clear_output();
        pthread_t producer_id[3], worker;
        run_worker = true;
        assert(!pthread_create(&worker, NULL, consume, NULL));
        for (int i = 0; i < 3; i++) {
            payload[i][0] = round;
            assert(!pthread_create(&producer_id[i], NULL, producer, &sources[i]));
        }
        pthread_barrier_wait(&go);
        /* Unchanged control write during the burst must not invalidate any source. */
        set_config("{\"uart_baudrate\":115200}", false, false);
        for (int i = 0; i < 3; i++) assert(!pthread_join(producer_id[i], NULL));
        pthread_mutex_lock(&wake_lock);
        run_worker = false;
        pthread_cond_signal(&wake);
        pthread_mutex_unlock(&wake_lock);
        assert(!pthread_join(worker, NULL));
        assert(app_mqtt_dp_flush(true) == DP_SENT);
        for (int src = 0; src < 3; src++) expect((src+step)%3, payload[src], 600);
    }
    assert(!pthread_barrier_destroy(&go));
    data_pipe_get_stats(&b);
    for (int i = 0; i < 3; i++) {
        assert(b.offered[i] - a.offered[i] == 60000 && b.rx[i] - a.rx[i] == 60000);
        assert(b.tx[i] - a.tx[i] == 60000 && b.dropped[i] == a.dropped[i]);
        assert(b.overrun[i] == a.overrun[i] && b.queue_used[i] == 0);
    }
    tb = false;
    puts("PASS 100 three-source bursts + control, 180000 B matched with no loss");
}

static void boot_restore(void)
{
    clear_output();
    set_config("{\"uart_baudrate\":9600,\"uart_parity_mode\":\"even\","
               "\"data_route_uart1\":4,\"data_route_ble\":0,\"data_route_mqtt\":1}", true, true);
    assert(stored.uart_baudrate == 9600 && hw.baud_rate == 115200);
    s_config = stored;
    data_pipe_apply_routes(0, 0, 0);
    assert(config_apply_domain_apply(CFG_DOMAIN_DATAPIPE) == ESP_OK);
    assert(app_uart_apply_config() == ESP_OK && readers == 1);
    cJSON *r = app_cmd_build_uart_runtime();
    assert(cJSON_GetNumberValue(GET(GET(r,"active"),"baudrate")) == 9600);
    assert(!strcmp(cJSON_GetStringValue(GET(GET(r,"active"),"frame")), "8E1"));
    cJSON_Delete(r);
    feed(UART, 600);
    feed(MQTT, 600);
    drain();
    expect(UART, payload[MQTT], 600);
    expect(MQTT, payload[UART], 600);
    expect(BLE, NULL, 0);
    puts("PASS mock startup reload, 9600 8E1, UART/MQTT both directions, single UART reader");
}

#include "test_tx.h"
#include "test_ble_tx.h"

/* Change DATA subscription before reassembly completes. Only BLE is stale. */
static void mqtt_input_cutover(void)
{
    unsigned char encoded[801];
    char json[840];
    EVP_EncodeBlock(encoded, payload[MQTT], 600);
    int len = snprintf(json, sizeof(json), "{\"data\":\"%s\"}", encoded);
    routes(0, 0, 3);
    for (unsigned i = 0; i < 4; ++i) {
        tb = i >= 2;
        const char *topic = tb ? "v1/devices/me/attributes" : s_data_down_topic;
        const void *bytes = tb ? (const void *)json : (const void *)burst;
        int n = tb ? len : (int)sizeof(burst);
        size_t raw = tb ? 600 : sizeof(burst);
        data_pipe_stats_t a, b;
        data_pipe_get_stats(&a);
        clear_output();
        fragment(topic, bytes, 512, 0, n);
        if (i & 1) reuse_connection();
        else resubscribe();
        for (int off = 512; off < n; off += 512) {
            int count = n - off < 512 ? n - off : 512;
            fragment(NULL, (const uint8_t *)bytes + off, count, off, n);
        }
        drain();
        data_pipe_get_stats(&b);
        expect(UART, tb ? payload[MQTT] : burst, raw);
        expect(BLE, NULL, 0);
        assert(b.dropped[BLE] - a.dropped[BLE] == raw);
        clear_output();
        feed(MQTT, 128);
        drain();
        expect(UART, payload[MQTT], 128);
        expect(BLE, payload[MQTT], 128);
    }
    tb = false;
    puts("PASS MQTT fragments across BLE subscription and connection changes, UART intact");
}

enum uart_switch_mode { TO_MQTT, BACK_TO_BLE, OTHER_SOURCE };
static enum uart_switch_mode switch_mode;

static void switch_after_read(void)
{
    assert(serial_left == 344);
    if (switch_mode == OTHER_SOURCE) {
        data_pipe_apply_routes(2, 0, 1);
    } else {
        data_pipe_apply_routes(4, 0, 0);
        if (switch_mode == BACK_TO_BLE) data_pipe_apply_routes(2, 0, 0);
    }
    serial_left += 128; /* Make the next bytes in burst visible after the switch. */
}

static void uart_input_cutover(void)
{
    routes(2, 0, 0);
    for (int i = TO_MQTT; i <= OTHER_SOURCE; ++i) {
        data_pipe_apply_routes(2, 0, 0);
        clear_output();
        data_pipe_stats_t a, b;
        data_pipe_get_stats(&a);
        pthread_t reader;
        serial_bytes = burst;
        serial_left = 600;
        switch_mode = (enum uart_switch_mode)i;
        after_serial_unlock = switch_after_read;
        assert(!pthread_create(&reader, NULL, read_serial, NULL));
        assert(!pthread_join(reader, NULL) && !serial_left && !after_serial_unlock);
        drain();
        data_pipe_get_stats(&b);
        size_t stale = i == OTHER_SOURCE ? 0 : 600;
        assert(b.stale_input[UART] - a.stale_input[UART] == stale);
        expect(BLE, burst + stale, i == TO_MQTT ? 0 : 728 - stale);
        expect(MQTT, burst + 600, i == TO_MQTT ? 128 : 0);
    }
    clear_output();
    data_pipe_apply_routes(4, 0, 0);
    feed(UART, 128);
    drain();
    expect(MQTT, payload[UART], 128);
    expect(BLE, NULL, 0);
    puts("PASS UART read, ring backlog and first fresh data across route changes");
}

#include "test_cloud.h"
#include "test_ota_tb.h"
#include "test_ota_download.h"

int main(void)
{
    setbuf(stdout, NULL);
    begin();
    for (unsigned i = 0; i < 3; ++i) {
        for (unsigned j = 0; j < 600; ++j) payload[i][j] = (uint8_t)(37*j+83*i);
        payload[i][5] = 0;
    }
    matrix();
    for (unsigned i = 0; i < 10; i++) {
        long_downlink();
        long_uplink();
    }
    puts("PASS 10 x 4096 B each way, transient UART ring and MQTT outbox pressure");
    test_ble_tx();
    uart_short_reads();
    uart_runtime_stats();
    mqtt_input_cutover();
    uart_input_cutover();
    sdk_stall();
    slow_uart();
    held_route();
    staggered_fanout();
    enqueue_boundaries();
    partial_notify();
    initial_snapshot();
    test_cloud();
    test_ota_tb();
    test_ota_download();
    switch_and_recover();
    congestion();
    concurrent();
    boot_restore();
    flush_overlap();
    tb = true;
    flush_overlap();
    puts("PASS DP-05 Host gateway integration");
    return 0;
}
