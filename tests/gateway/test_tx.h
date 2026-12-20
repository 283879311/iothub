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

    assert(app_mqtt_dataplane_write(burst, 224, NULL) == 224);
    outbox = APP_MQTT_DP_OUTBOX_LIMIT + 1;
    assert(app_mqtt_dp_flush());
    expect(MQTT, NULL, 0);
    outbox = 0;
    assert(app_mqtt_dp_flush() && app_mqtt_dp_flush());
    expect(MQTT, burst, 224);
    clear_output();
    assert(app_mqtt_dataplane_write(burst, 20, NULL) == 20);
    atomic_fetch_add(&s_dp_session, 1);
    feed(UART, 20);
    drain();
    expect(MQTT, payload[UART], 20);
    clear_output();
    unsigned failed = s_dp_flush_fail_bytes;
    assert(app_mqtt_dataplane_write(burst, 120, NULL) == 120);
    outbox = APP_MQTT_DP_OUTBOX_LIMIT + 1;
    for (unsigned i = 0; i < DATA_PIPE_BUSY_MS / APP_MQTT_DP_FLUSH_PERIOD_MS; ++i)
        assert(app_mqtt_dp_flush());
    assert(!app_mqtt_dp_flush());
    assert(s_dp_flush_fail_bytes - failed == 120);
    outbox = 0;
    assert(app_mqtt_dp_flush());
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
    assert(app_mqtt_dataplane_write(burst, 20, NULL) == 20);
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
    expect(UART, burst, uart_first ? 256 : 0);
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
