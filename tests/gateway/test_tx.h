/* Real gateway callbacks. Time advances only at a worker's timed wait. */
static uint8_t burst[4096];

static void long_downlink(void)
{
    for (size_t i = 0; i < sizeof(burst); ++i) burst[i] = i * 37 + (i >> 8);
    routes(0, 0, 3);
    clear_output();
    unsigned before = waits;
    tx_space = 2048;
    tx_drain = 64;
    publish(s_data_down_topic, burst, sizeof(burst));
    drain();

    expect(UART, burst, sizeof(burst));
    expect(BLE, burst, sizeof(burst));
    assert(waits - before == 32);
    tx_space = 2048;
    tx_drain = 0;
}

static TickType_t busy_start;

static void release_outbox(void)
{
    if (ticks - busy_start >= pdMS_TO_TICKS(1200)) outbox = 0;
}

static void long_uplink(void)
{
    routes(4, 0, 0);
    clear_output();
    on_wait = release_outbox;
    charge_outbox = true;
    outbox = 0;
    /* With delayed ACKs, 15 packets occupy 4320 bytes. Cross a tick wrap. */
    ticks = busy_start = UINT32_MAX - 100;
    unsigned before = atomic_load(&s_dp_enqueued_bytes);
    for (size_t off = 0; off < sizeof(burst); off += 2048) {
        serial_bytes = burst + off;
        serial_left = 2048;
        pthread_t reader;
        assert(!pthread_create(&reader, NULL, read_serial, NULL));
        assert(!pthread_join(reader, NULL) && !serial_left);
        drain();
    }

    expect(MQTT, burst, sizeof(burst));
    assert(atomic_load(&s_dp_enqueued_bytes) - before == 4096);
    assert(ticks - busy_start == pdMS_TO_TICKS(1200));
    on_wait = NULL;
    charge_outbox = false;
    outbox = 0;
}

static void change_route(void)
{
    /* Another source and the ready fan-out have progressed despite UART pressure. */
    expect(BLE, burst, 256);
    expect(MQTT, payload[UART], 256);
    data_pipe_apply_routes(4, 0, 2);
    data_pipe_apply_routes(4, 0, 3);
    tx_space = 2048;
    on_wait = NULL;
}

static void held_route(void)
{
    routes(4, 0, 3);
    clear_output();
    data_pipe_stats_t a, b;
    data_pipe_get_stats(&a);
    tx_space = 0;
    on_wait = change_route;
    publish(s_data_down_topic, burst, sizeof(burst));
    feed(UART, 256);
    drain();
    data_pipe_get_stats(&b);
    assert(b.stale[MQTT] - a.stale[MQTT] == 4096);
    expect(UART, NULL, 0);
    expect(BLE, burst, 256);

    clear_output();
    tx_short = 41;
    feed(MQTT, 256);
    drain();
    expect(UART, payload[MQTT], 41);
    expect(BLE, payload[MQTT], 256);
    data_pipe_get_stats(&a);
    assert(a.dropped[UART] - b.dropped[UART] == 215);
    tx_short = 0;
    puts("PASS held A-B-A generation, independent output and no replay of UART short write");
}

static void enqueue_boundaries(void)
{
    routes(4, 0, 0);
    clear_output();
    unsigned calls = enqueue_calls;
    assert(data_pipe_feed(UART, burst, 224));
    assert(data_pipe_feed(UART, burst + 224, 256));
    enqueue_error = -2;
    drain();
    expect(MQTT, burst, 480);
    assert(enqueue_calls - calls == 3); /* refused, full, tail */
    clear_output();
    calls = enqueue_calls;
    enqueue_error = -1;
    feed(UART, 256);
    drain();
    assert(enqueue_calls - calls == 1);
    expect(MQTT, NULL, 0);

    assert(app_mqtt_dataplane_write(burst, 224, s_dp_sender) == 224);
    outbox = APP_MQTT_DP_OUTBOX_LIMIT + 1;
    assert(app_mqtt_dp_flush(true) == DP_BUSY);
    expect(MQTT, NULL, 0);
    outbox = 0;
    assert(app_mqtt_dp_flush(true) == DP_SENT && app_mqtt_dp_flush(true) == DP_SENT);
    expect(MQTT, burst, 224);
    clear_output();
    assert(app_mqtt_dataplane_write(burst, 20, s_dp_sender) == 20);
    atomic_fetch_add(&s_dp_session, 1);
    feed(UART, 20);
    drain();
    expect(MQTT, payload[UART], 20);
    clear_output();
    unsigned failed = s_dp_flush_fail_bytes;
    assert(app_mqtt_dataplane_write(burst, 120, s_dp_sender) == 120);
    outbox = APP_MQTT_DP_OUTBOX_LIMIT + 1;
    ticks = UINT32_MAX - 10;
    assert(app_mqtt_dp_flush(true) == DP_BUSY);
    ticks += pdMS_TO_TICKS(DATA_PIPE_BUSY_MS) - 1;
    assert(app_mqtt_dp_flush(true) == DP_BUSY);
    ticks++;
    assert(app_mqtt_dp_flush(true) == DP_FAILED);
    assert(s_dp_flush_fail_bytes - failed == 120);
    outbox = 0;
    assert(app_mqtt_dp_flush(true) == DP_SENT);
    expect(MQTT, NULL, 0);
    puts("PASS -2 rollback, terminal failure, timer pressure and reconnect");
}

static pthread_t tick;

static void finish_timer(void)
{
    pthread_mutex_lock(&barrier);
    release_send = true;
    pthread_cond_broadcast(&ready);
    pthread_mutex_unlock(&barrier);
    assert(!pthread_join(tick, NULL));
    hold_send = false;
    on_wait = NULL;
}

static void hold_timer(void)
{
    hold_send = true;
    in_send = release_send = false;
    assert(!pthread_create(&tick, NULL, timer, NULL));
    pthread_mutex_lock(&barrier);
    while (!in_send) pthread_cond_wait(&ready, &barrier);
    pthread_mutex_unlock(&barrier);
    on_wait = finish_timer;
}

static void flush_overlap(void)
{
    routes(0, 4, 0);
    clear_output();
    unsigned calls = enqueue_calls;
    /* E01A: 240 + 240 + 120, giving a full packet, 224 B timer tail and 120 B. */
    app_ble_dataplane_on_write(burst, 240);
    app_ble_dataplane_on_write(burst + 240, 240);
    pthread_t worker;
    assert(!pthread_create(&worker, NULL, consume, NULL));
    assert(!pthread_join(worker, NULL));
    expect(MQTT, burst, 256);
    hold_timer();
    app_ble_dataplane_on_write(burst + 480, 120);
    drain();
    assert(!on_wait && enqueue_calls - calls == 3);
    expect(MQTT, burst, 600);

    /* Baseline accepted only 276 of these 296 bytes while the timer was busy. */
    routes(4, 0, 0);
    clear_output();
    assert(app_mqtt_dataplane_write(burst, 20, s_dp_sender) == 20);
    hold_timer();
    assert(data_pipe_feed(UART, burst + 20, 256));
    assert(data_pipe_feed(UART, burst + 276, 20));
    drain();
    assert(!on_wait);
    expect(MQTT, burst, 296);
    routes(0, 4, 0);

    /* Identical application inputs are legitimate. Never deduplicate by content. */
    clear_output();
    for (int i = 0; i < 2; ++i) {
        app_ble_dataplane_on_write(burst + 256, 224);
        drain();
    }
    assert(output[MQTT].n == 448);
    assert(!memcmp(output[MQTT].buf, burst + 256, 224));
    assert(!memcmp(output[MQTT].buf + 224, burst + 256, 224));
    puts("PASS 256+224+120 timer overlap, no local duplicate, repeated inputs preserved");
}

static bool uart_first;
static void recover_one_destination(void)
{
    if (ticks - busy_start == 1) {
        expect(UART, NULL, 0);
        expect(MQTT, NULL, 0);
        if (uart_first) tx_space = 2048;
        else outbox = 0;
        return;
    }
    expect(UART, burst, uart_first ? 384 : 0);
    expect(MQTT, burst, uart_first ? 0 : 256);
    if (ticks - busy_start == 10) {
        tx_space = 2048;
        outbox = 0;
        on_wait = NULL;
    }
}

static void staggered_fanout(void)
{
    routes(0, 5, 0);
    for (unsigned i = 0; i < 2; ++i) {
        clear_output();
        uart_first = i == 0;
        busy_start = ticks;
        on_wait = recover_one_destination;
        tx_space = 0;
        outbox = APP_MQTT_DP_OUTBOX_LIMIT + 1;
        app_ble_dataplane_on_write(burst, 256);
        app_ble_dataplane_on_write(burst + 256, 128);
        drain();
        assert(!on_wait);
        expect(UART, burst, 384);
        expect(MQTT, burst, 384);
        expect(BLE, NULL, 0);
    }
    puts("PASS simultaneous UART/MQTT pressure, both recovery orders, no duplicate fan-out");
}

/* DP-07B: freeze the sender inside SDK enqueue. The data_pipe pthread must
 * complete both ready legs before the test will release that SDK call. */
static void release_sdk_after_local_io(void)
{
    expect(UART, payload[BLE], 128);
    expect(BLE, payload[UART], 256);
    expect(MQTT, NULL, 0);
    finish_timer();
}

static void sdk_stall(void)
{
    routes(6, 1, 0);
    clear_output();
    unsigned calls = enqueue_calls;
    mqtt_lock_busy = true;
    assert(app_mqtt_dataplane_write(burst, 256, s_dp_sender) == DATA_PIPE_WRITE_BUSY);
    mqtt_lock_busy = false;
    assert(app_mqtt_dataplane_write(burst, 256, s_dp_sender) == 256);
    assert(enqueue_calls == calls && sender_pending);
    sender_pending = false;
    hold_timer();
    on_wait = release_sdk_after_local_io;
    feed(UART, 256);
    feed(BLE, 128);
    drain();
    assert(!on_wait && enqueue_calls == calls + 2);
    expect(UART, payload[BLE], 128);
    expect(BLE, payload[UART], 256);
    assert(output[MQTT].n == 512 && !memcmp(output[MQTT].buf, burst, 256));
    assert(!memcmp(output[MQTT].buf + 256, payload[UART], 256));

    /* Reconnect before processing a full packet plus its suffix. */
    clear_output();
    assert(app_mqtt_dataplane_write(burst, 224, s_dp_sender) == 224);
    assert(app_mqtt_dataplane_write(burst + 224, 256, s_dp_sender) == 256);
    unsigned failed = s_dp_flush_fail_bytes;
    atomic_fetch_add(&s_dp_session, 1);
    service_sender();
    assert(s_dp_flush_fail_bytes - failed == 480 && !sender_pending);
    expect(MQTT, NULL, 0);
    assert(app_mqtt_dataplane_write(burst, 20, s_dp_sender) == 20);
    assert(app_mqtt_dp_flush(false) == DP_SENT); /* late wake must not flush new tail */
    expect(MQTT, NULL, 0);
    assert(app_mqtt_dp_flush(true) == DP_SENT);
    expect(MQTT, burst, 20);
    puts("PASS DP-07B SDK stall, local bidirectional progress and session change");
}

static TickType_t wire_ticks, last_release;

static void drain_uart_item(void)
{
    if (ticks - last_release >= wire_ticks) {
        last_release = ticks;
        tx_space += 256;
    }
}

static void slow_uart(void)
{
    routes(0, 0, 1);
    const unsigned baud[] = {300, 1200, 2400};
    for (unsigned i = 0; i < sizeof(baud)/sizeof(baud[0]); ++i) {
        s_config.uart_baudrate = baud[i];
        s_config.uart_parity_mode = UART_PARITY_DISABLE;
        s_config.uart_stop_bits = 1;
        assert(app_uart_apply_config() == ESP_OK);
        clear_output();
        tx_space = 2048;
        paced_uart = true;
        ticks = last_release = UINT32_MAX - 100;
        wire_ticks = pdMS_TO_TICKS((256u * 10 * 1000 + baud[i] - 1) / baud[i]);
        on_wait = drain_uart_item;
        data_pipe_stats_t a, b;
        data_pipe_get_stats(&a);
        publish(s_data_down_topic, burst, sizeof(burst));
        drain();
        data_pipe_get_stats(&b);
        assert(b.busy_timeout[UART] == a.busy_timeout[UART] && b.dropped[UART] == a.dropped[UART]);
        expect(UART, burst, sizeof(burst));
        on_wait = NULL;
        paced_uart = false;
    }
    /* A short tail may still have to wait for a full preceding 8E2 block.
     * Check the actual finite deadline and restore the standard 2 s budget. */
    for (int slow = 1; slow >= 0; --slow) {
        s_config.uart_baudrate = slow ? 300 : 115200;
        s_config.uart_parity_mode = slow ? UART_PARITY_EVEN : UART_PARITY_DISABLE;
        s_config.uart_stop_bits = slow ? 2 : 1;
        assert(app_uart_apply_config() == ESP_OK);
        clear_output();
        tx_space = 0;
        busy_start = ticks;
        data_pipe_stats_t a, b;
        data_pipe_get_stats(&a);
        feed(MQTT, 20);
        drain();
        data_pipe_get_stats(&b);
        assert(ticks - busy_start == pdMS_TO_TICKS(slow ? 20730 : 2000));
        assert(b.busy_timeout[UART] - a.busy_timeout[UART] == 20);
        expect(UART, NULL, 0);
    }
    tx_space = 2048;
    puts("PASS DP-07B 300/1200/2400 baud 4096 B, 8E2 deadline and 115200 restore");
}

/* R-01: pause a forwarding write exactly at unlock. A command on a second
 * thread must observe the complete first record and remain the latest writer. */
static app_uart_status_t uart_at_handoff;

static void *command_after_forward(void *arg)
{
    (void)arg;
    assert(app_uart_get_status(&uart_at_handoff));
    unsigned sent = 0;
    assert(app_uart_send_data("hex", "42 43 44", &sent) == ESP_OK && sent == 3);
    return NULL;
}

static void handoff_at_uart_unlock(void)
{
    pthread_t command;
    tx_short = 0;
    assert(!pthread_create(&command, NULL, command_after_forward, NULL));
    assert(!pthread_join(command, NULL));
}

static void uart_runtime_stats(void)
{
    const uint8_t input[] = {'A', 0, 'X'};
    const uint8_t delivered[] = {'A', 0, 'B', 'C', 'D'};
    app_uart_status_t before, last;
    routes(0, 1, 0);
    clear_output();
    assert(app_uart_get_status(&before));
    size_t saved_space = tx_space;
    tx_space = 2048;
    tx_short = 2;
    assert(data_pipe_feed(BLE, input, sizeof(input)));
    after_serial_unlock = handoff_at_uart_unlock;
    drain();
    assert(!after_serial_unlock && !tx_short);
    expect(UART, delivered, sizeof(delivered));
    assert(uart_at_handoff.tx_sequence - before.tx_sequence == 1);
    assert(uart_at_handoff.last_bytes_sent == 2);
    assert(!strcmp(uart_at_handoff.last_tx_encoding, "plain"));
    assert(!strcmp(uart_at_handoff.last_tx_preview, "A\\x00"));
    assert(app_uart_get_status(&last));
    assert(last.tx_sequence - before.tx_sequence == 2);
    assert(last.last_send_at_ms > uart_at_handoff.last_send_at_ms);

    /* Preserve the last accepted write across backpressure, errors and zero writes. */
    tx_space = 0;
    assert(app_uart_send_data("text", "busy", NULL) == ESP_ERR_NO_MEM);
    tx_space = 2048;
    tx_write_result = -1;
    assert(app_uart_send_data("text", "fail", NULL) == ESP_FAIL);
    tx_write_result = 0;
    unsigned sent = 42;
    assert(app_uart_send_data("text", "empty", &sent) == ESP_OK && sent == 0);
    tx_write_result = 1;
    tx_space = saved_space;
    cJSON *r = app_cmd_build_uart_runtime();
    assert(r && cJSON_GetNumberValue(GET(r, "rx_sequence")) == before.rx_sequence);
    assert(cJSON_GetNumberValue(GET(r, "tx_sequence")) == last.tx_sequence);
    assert(cJSON_GetNumberValue(GET(r, "last_bytes_sent")) == 3);
    assert(cJSON_GetNumberValue(GET(r, "last_send_at_ms")) == (double)last.last_send_at_ms);
    assert(!strcmp(cJSON_GetStringValue(GET(r, "last_tx_encoding")), "hex"));
    assert(!strcmp(cJSON_GetStringValue(GET(r, "last_tx_preview")), "BCD"));
    cJSON_Delete(r);
    expect(UART, delivered, sizeof(delivered));
    clear_output();
    puts("PASS R-01 UART read counts, short write, command handoff and runtime snapshot");
}
