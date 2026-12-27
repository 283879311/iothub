/* Inject faults at SDK calls. Bytes and boundaries match the two D5 failures
 * at ATT MTU 256 (16 blocks split into 253 + 3). */
static void ble_tail_pressure(void)
{
    routes(0, 0, 3);
    s_mtu = 256;
    for (unsigned round = 0; round < 30; ++round) {
        unsigned i = 31 + round % 2;
        clear_output();
        data_pipe_stats_t a, b;
        data_pipe_get_stats(&a);
        fail_notify = notify_calls + i;
        publish(s_data_down_topic, burst, 4096);
        drain();
        data_pipe_get_stats(&b);
        if (round < 2) printf("BLE ENOMEM at notify %u: %zu/4096 B\n", i, output[BLE].n);
        expect(BLE, burst, 4096);
        expect(UART, burst, 4096);
        assert(!mbufs_live && b.tx[BLE] - a.tx[BLE] == 4096);
        assert(b.dropped[BLE] == a.dropped[BLE] && b.ble_deferred - a.ble_deferred == 1);
        assert(b.ble_resumed - a.ble_resumed == 1 && b.ble_partial - a.ble_partial == (i == 32));
    }
    puts("PASS 30x4096 MQTT -> BLE+UART, no repeated prefix or fan-out");
}

static void cmd_during_burst(void)
{
    /* Only DATA is paced. The CMD callback can still send a multi-part reply. */
    assert(free_mbufs == 38 && !mbufs_live);
    uint32_t session = data_pipe_ble_session();
    assert(app_ble_gatts_cmd_notify_session(burst, 300, session + 1) == 0);
    assert(app_ble_gatts_cmd_notify_session(burst, 300, session) == 300);
    free_mbufs = 56;
}

static void ble_command_reserve(void)
{
    routes(2, 0, 0);
    s_mtu = 256;
    charge_mbufs = true;
    on_wait = cmd_during_burst;
    for (unsigned round = 0; round < 30; ++round) {
        clear_output();
        cmd_sent = 0;
        for (unsigned off = 0; off < sizeof(burst); off += 2048) {
            pthread_t reader;
            serial_bytes = burst + off;
            serial_left = 2048;
            assert(!pthread_create(&reader, NULL, read_serial, NULL));
            assert(!pthread_join(reader, NULL) && !serial_left);
            drain();
        }
        expect(BLE, burst, 4096);
        assert(cmd_sent && !mbufs_live);
    }
    free_mbufs = 56;
    on_wait = NULL;
    charge_mbufs = false;
    puts("PASS 30x4096 UART -> BLE with CMD replies under simulated pool pressure");
}

static void resubscribe(void)
{
    app_ble_gatts_nimble_on_subscribe(s_conn_handle, s_tx_val_handle, 0);
    app_ble_gatts_nimble_on_subscribe(s_conn_handle, s_tx_val_handle, 1);
    on_wait = NULL;
}

static void reuse_connection(void)
{
    s_connected = false;
    s_data_subscribed = false;
    data_pipe_ble_disconnected();
    s_connected = true; /* same numeric connection handle */
    app_ble_gatts_nimble_on_subscribe(s_conn_handle, s_tx_val_handle, 1);
    on_wait = NULL;
}

static void switch_ble_route(void)
{
    data_pipe_apply_routes(0, 0, 1);
    data_pipe_apply_routes(0, 0, 2);
    on_wait = NULL;
}

static void ble_cancel_tail(void)
{
    routes(0, 0, 2);
    void (*changes[])(void) = {reuse_connection, resubscribe, switch_ble_route};
    for (unsigned i = 0; i < 3; ++i) {
        clear_output();
        data_pipe_stats_t a, b;
        data_pipe_get_stats(&a);
        fail_notify = notify_calls + 2;
        on_wait = changes[i];
        publish(s_data_down_topic, burst, sizeof(burst));
        drain();
        data_pipe_get_stats(&b);
        assert(!on_wait && !mbufs_live);
        expect(BLE, burst, 253);
        expect(UART, NULL, 0);
        assert(b.tx[BLE] - a.tx[BLE] == 253);
        assert(b.dropped[BLE] - a.dropped[BLE] + b.stale[MQTT] - a.stale[MQTT] == 4096-253);
        clear_output();
        feed(MQTT, 128);
        drain();
        expect(BLE, payload[MQTT], 128);
    }
    /* Even when invalidation occurs inside the allocator, do not submit
     * the already constructed notification to a reused handle. */
    before_submit = reuse_connection;
    clear_output();
    feed(MQTT, 128);
    drain();
    before_submit = NULL;
    expect(BLE, NULL, 0);
    assert(!mbufs_live);
    puts("PASS disconnect, DATA unsubscribe, reused handle and A-B-A drop old tail");
}

static void hold_pool(void)
{
    free_mbufs = 0;
    on_wait = NULL;
}

static void ble_pressure_boundaries(void)
{
    routes(2, 0, 0);
    clear_output();
    s_mtu = 23;
    fail_alloc = alloc_calls + 2;
    fail_append = alloc_calls + 3;
    fail_notify = notify_calls + 2;
    feed(UART, 600);
    drain();
    expect(BLE, payload[UART], 600);
    assert(!mbufs_live && alloc_calls > fail_append && notify_calls > fail_notify);

    clear_output();
    s_mtu = 256;
    data_pipe_stats_t a, b;
    data_pipe_get_stats(&a);
    ticks = UINT32_MAX - 10;
    fail_notify = notify_calls + 2;
    on_wait = hold_pool;
    feed(UART, 256);
    drain();
    data_pipe_get_stats(&b);
    expect(BLE, payload[UART], 253);
    assert(b.busy_timeout[BLE] - a.busy_timeout[BLE] == 3);
    assert(b.dropped[BLE] - a.dropped[BLE] == 3);
    assert(b.tx[BLE] - a.tx[BLE] == 253);
    free_mbufs = 56;
    clear_output();
    feed(UART, 256);
    drain();
    expect(BLE, payload[UART], 256);
    puts("PASS allocation/append/notify pressure, tick wrap and 3 B timeout");
}

static void check_fanout_during_pause(void)
{
    expect(BLE, payload[UART], 253);
    expect(MQTT, payload[UART], 256);
    expect(UART, payload[MQTT], 256);
    on_wait = NULL;
}

static void ble_two_sources(void)
{
    routes(6, 0, 3);
    clear_output();
    s_mtu = 256;
    fail_notify = notify_calls + 2;
    on_wait = check_fanout_during_pause;
    feed(UART, 256);
    feed(MQTT, 256);
    drain();
    assert(!on_wait && output[BLE].n == 512);
    assert(!memcmp(output[BLE].buf, payload[UART], 256));
    assert(!memcmp(output[BLE].buf + 256, payload[MQTT], 256));
    expect(MQTT, payload[UART], 256);
    expect(UART, payload[MQTT], 256);
    puts("PASS BLE preserves block boundaries across sources while UART and MQTT progress");
}

static void ble_overload_recovery(void)
{
    /* Worst case: all 8192 bytes offered before the worker is scheduled.
     * Only the existing eight UART slots can be accepted. */
    static uint8_t raw[8192];
    memcpy(raw, burst, 4096);
    memcpy(raw + 4096, burst, 4096);
    routes(2, 0, 0);
    clear_output();
    data_pipe_stats_t a, b;
    data_pipe_get_stats(&a);
    cmd_sent = 0;
    charge_mbufs = true;
    on_wait = cmd_during_burst;
    pthread_t reader;
    serial_bytes = raw;
    serial_left = sizeof(raw);
    assert(!pthread_create(&reader, NULL, read_serial, NULL));
    assert(!pthread_join(reader, NULL) && !serial_left);
    drain();
    data_pipe_get_stats(&b);
    expect(BLE, raw, 2048);
    assert(cmd_sent == 300 && !mbufs_live);
    assert(b.overrun[UART] - a.overrun[UART] == 6144 && b.dropped[BLE] == a.dropped[BLE]);
    free_mbufs = 56;
    charge_mbufs = false;
    on_wait = NULL;
    clear_output();
    feed(UART, 128);
    drain();
    expect(BLE, payload[UART], 128);
    puts("PASS UART 8192 B overload, bounded admission, CMD and clean recovery");
}

static void test_ble_tx(void)
{
    ble_tail_pressure();
    ble_command_reserve();
    ble_cancel_tail();
    ble_pressure_boundaries();
    ble_two_sources();
    ble_overload_recovery();
}

/* Synthetic service windows, not a reconstruction of the device's exact timing.
 * Before coalescing, 10 x 120 B between the last two drains needs ten slots:
 * the two rejected reads start at offset 3840, then the 16 B tail fits. */
static void release_uart_slice(void)
{
    size_t off = (size_t)(serial_bytes - burst);
    assert(!serial_left && off && off <= 4080 && off % 120 == 0);
    if (off % 960 == 0 || off == 4080) drain();
    if (off == 4080) on_serial_tick = NULL;
    serial_left = off == 4080 ? 16 : 120;
}

static void cutover_partial_route(void)
{
    on_serial_tick = NULL;
    data_pipe_apply_routes(4, 0, 0);
    serial_left = 128;
}

static void cutover_partial_ble(void)
{
    on_serial_tick = NULL;
    resubscribe();
    serial_left = 128;
}

static void trickle_uart(void)
{
    size_t off = (size_t)(serial_bytes - burst);
    assert(!serial_left && off <= 5);
    if (off == 5) {
        data_pipe_stats_t stats;
        data_pipe_get_stats(&stats);
        assert(stats.queue_used[UART] == 1); /* first four bytes reached the age limit */
        on_serial_tick = NULL;
    } else {
        serial_left = 1;
    }
}

static void run_uart_slices(size_t first, void (*step)(void))
{
    pthread_t reader;
    clear_output();
    serial_bytes = burst;
    serial_left = first;
    on_serial_tick = step;
    assert(!pthread_create(&reader, NULL, read_serial, NULL));
    assert(!pthread_join(reader, NULL) && !serial_left && !on_serial_tick);
    drain();
}

static void uart_short_reads(void)
{
    data_pipe_stats_t a, b;
    routes(2, 0, 0);
    s_mtu = 256;
    data_pipe_get_stats(&a);
    unsigned before = notify_calls;
    run_uart_slices(120, release_uart_slice);
    data_pipe_get_stats(&b);
    expect(BLE, burst, sizeof(burst));
    expect(MQTT, NULL, 0);
    assert(b.overrun[UART] == a.overrun[UART] && b.dropped[BLE] == a.dropped[BLE]);
    assert(b.rx[UART] - a.rx[UART] == sizeof(burst) && notify_calls - before == 32);

    app_uart_status_t rx_before, rx_after;
    assert(app_uart_get_status(&rx_before));
    run_uart_slices(1, trickle_uart);
    expect(BLE, burst, 5);
    /* Five positive reads, despite idle polls and delivery in two batches. */
    assert(app_uart_get_status(&rx_after));
    assert(rx_after.rx_sequence - rx_before.rx_sequence == 5);
    data_pipe_get_stats(&a);
    run_uart_slices(120, cutover_partial_route);
    data_pipe_get_stats(&b);
    assert(b.stale_input[UART] - a.stale_input[UART] == 120);
    assert(app_uart_get_status(&rx_after));
    assert(rx_after.rx_sequence - rx_before.rx_sequence == 7); /* stale 120 + fresh 128 */
    expect(BLE, NULL, 0);
    expect(MQTT, burst + 120, 128);

    data_pipe_apply_routes(6, 0, 0);
    run_uart_slices(120, cutover_partial_ble);
    expect(BLE, burst + 120, 128);
    expect(MQTT, burst, 248);
    data_pipe_get_stats(&a);
    assert(a.dropped[BLE] - b.dropped[BLE] == 120);
    data_pipe_apply_routes(2, 0, 0);
    puts("PASS UART 120 B short reads, 4096 B BLE, timed tail and partial cutovers");
}
