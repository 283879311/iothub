/* DP-01: from the repository root run make -C tests/mqtt_event_guard run
 * with a C11 compiler, make and Python 3 (the existing restart checks).
 * This target writes local test binaries and reports assertions on stdout
 * or stderr. Exit 0 requires the production assembler and topic classifier
 * to pass the cases below. No broker, device, UART, or NVS access.
 * The ESP event loop, JSON parsing and downstream delivery are outside
 * this host test. Keep the command output with the run's build evidence. */
#include "mqtt_rx.h"

#include <assert.h>
#include <limits.h>
#include <stdio.h>
#include <string.h>

static const char down[] = "iothub/test/data/down";
static const char rpc[] = "v1/devices/me/rpc/request/7";
static app_mqtt_rx_t rx;
static char payload[4096 + 1];

static app_mqtt_rx_result_t push(const char *topic, const char *data, int len,
                                 int offset, int total, int id)
{
    app_mqtt_fragment_t part = {
        .topic = topic, .topic_len = topic ? (int)strlen(topic) : 0,
        .data = data, .data_len = len, .offset = offset,
        .total = total, .msg_id = id,
    };
    return app_mqtt_rx_push(&rx, &part, payload, sizeof(payload));
}

static void fragmented_rpc(void)
{
    char json[1200];
    const int n = snprintf(json, sizeof(json),
        "{\"id\":1,\"version\":\"1.0\",\"cmd\":\"device.info\",\"args\":{%1100s}}", "");
    char first_topic[sizeof(rpc)];
    char first_data[470];

    assert(n > 1024 && n < (int)sizeof(json));
    memcpy(first_topic, rpc, sizeof(rpc));
    memcpy(first_data, json, sizeof(first_data));
    assert(push(first_topic, first_data, 470, 0, n, 7) == APP_MQTT_RX_MORE);
    /* ESP-MQTT may recycle both buffers immediately after each callback. */
    memset(first_topic, 0, sizeof(first_topic));
    memset(first_data, 0, sizeof(first_data));
    assert(push(NULL, json + 470, 512, 470, n, 7) == APP_MQTT_RX_MORE);
    assert(push(NULL, json + 982, n - 982, 982, n, 7) == APP_MQTT_RX_COMPLETE);
    assert(strcmp(rx.topic, rpc) == 0 && memcmp(payload, json, n + 1) == 0);
    assert(app_mqtt_rx_route(rx.topic, true, down) == APP_MQTT_ROUTE_RPC);
    assert(push(NULL, json + 982, n - 982, 982, n, 7) == APP_MQTT_RX_DROP);
}

static void binary_boundaries(void)
{
    static const int sizes[] = {1, 20, 256, 511, 512, 513, 600, 1024, 4096};
    char bytes[4096];
    for (size_t i = 0; i < sizeof(bytes); ++i) {
        bytes[i] = (char)(i % 251);
    }
    for (size_t i = 0; i < sizeof(sizes) / sizeof(sizes[0]); ++i) {
        int total = sizes[i];
        int complete = 0;
        for (int off = 0; off < total;) {
            int count = total - off > 483 ? 483 : total - off;
            const char *topic = (off == 0 || i % 2) ? down : NULL;
            app_mqtt_rx_result_t result = push(topic, bytes + off, count, off, total, 0);
            off += count;
            assert(result == (off == total ? APP_MQTT_RX_COMPLETE : APP_MQTT_RX_MORE));
            complete += result == APP_MQTT_RX_COMPLETE;
        }
        assert(complete == 1 && memcmp(bytes, payload, total) == 0 && payload[total] == 0);
        assert(app_mqtt_rx_route(rx.topic, false, down) == APP_MQTT_ROUTE_DATA);
    }
    assert(push(down, bytes, 1, 0, 4097, 1) == APP_MQTT_RX_DROP);
    assert(push(NULL, bytes, 2, 1, 4097, 1) == APP_MQTT_RX_DROP);
}

static void recovery(void)
{
    assert(push(down, "ab", 2, 0, 4, 1) == APP_MQTT_RX_MORE);
    app_mqtt_rx_reset(&rx);  /* disconnect */
    assert(push(NULL, "cd", 2, 2, 4, 1) == APP_MQTT_RX_DROP);
    assert(push(down, "ab", 2, 0, 4, 1) == APP_MQTT_RX_MORE);
    assert(push(rpc, "{}", 2, 0, 2, 2) == APP_MQTT_RX_COMPLETE);
    assert(strcmp(rx.topic, rpc) == 0 && strcmp(payload, "{}") == 0);

    /* A header-only first callback can be followed by a topic-less offset 0. */
    assert(push(down, NULL, 0, 0, 2, 1) == APP_MQTT_RX_MORE);
    assert(push(NULL, "xy", 2, 0, 2, 1) == APP_MQTT_RX_COMPLETE);
    assert(strcmp(rx.topic, down) == 0 && strcmp(payload, "xy") == 0);
}

static void malformed(void)
{
    const app_mqtt_fragment_t bad[] = {
        {.data = "x", .data_len = 1, .total = 4, .offset = 3, .msg_id = 1}, /* gap */
        {.data = "x", .data_len = 1, .total = 4, .offset = 1, .msg_id = 1}, /* overlap */
        {.data = "xy", .data_len = 2, .total = 4, .offset = 2, .msg_id = 2},
        {.data = "xy", .data_len = 2, .total = 5, .offset = 2, .msg_id = 1},
        {.data = "xy", .data_len = 2, .total = 4, .offset = 2, .msg_id = 1,
         .topic = rpc, .topic_len = sizeof(rpc) - 1},
        {.data = NULL, .data_len = 2, .total = 4, .offset = 2, .msg_id = 1},
        {.data = "x", .data_len = INT_MAX, .total = 4, .offset = 2, .msg_id = 1},
        {.data = "x", .data_len = 1, .total = 4, .offset = -1, .msg_id = 1},
    };
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); ++i) {
        assert(push(down, "ab", 2, 0, 4, 1) == APP_MQTT_RX_MORE);
        assert(app_mqtt_rx_push(&rx, &bad[i], payload, sizeof(payload)) == APP_MQTT_RX_DROP);
        assert(push(NULL, "cd", 2, 2, 4, 1) == APP_MQTT_RX_DROP);
    }
    char topic[sizeof(rx.topic) + 1];
    memset(topic, 'x', sizeof(topic) - 1);
    topic[sizeof(topic) - 1] = 0;
    assert(push(topic, "x", 1, 0, 1, 1) == APP_MQTT_RX_DROP);
    assert(push(down, NULL, 0, 0, 0, 1) == APP_MQTT_RX_DROP);
    assert(push(down, "ok", 2, 0, 2, 1) == APP_MQTT_RX_COMPLETE);
}

static void routes(void)
{
    const char *attrs[] = {"v1/devices/me/attributes", "v1/devices/me/attributes/response/5"};
    for (int i = 0; i < 2; ++i) {
        assert(push(attrs[i], "{", 1, 0, 2, 3) == APP_MQTT_RX_MORE);
        assert(push(NULL, "}", 1, 1, 2, 3) == APP_MQTT_RX_COMPLETE);
        assert(app_mqtt_rx_route(rx.topic, true, down) ==
               (i == 0 ? APP_MQTT_ROUTE_ATTRIBUTES : APP_MQTT_ROUTE_BINDING));
        assert(app_mqtt_rx_route(rx.topic, false, down) == APP_MQTT_ROUTE_IGNORE);
    }
    assert(app_mqtt_rx_route("iothub/rpc", false, down) == APP_MQTT_ROUTE_RPC);
    assert(app_mqtt_rx_route("iothub/rpc", true, down) == APP_MQTT_ROUTE_IGNORE);
    assert(app_mqtt_rx_route("iothub/rpc/resp", false, down) == APP_MQTT_ROUTE_IGNORE);
    assert(app_mqtt_rx_route(rpc, false, down) == APP_MQTT_ROUTE_IGNORE);
    assert(app_mqtt_rx_route(down, true, down) == APP_MQTT_ROUTE_IGNORE);
    assert(app_mqtt_rx_route("iothub/other/data/down", false, down) == APP_MQTT_ROUTE_IGNORE);
}

int main(void)
{
    fragmented_rpc();
    binary_boundaries();
    recovery();
    malformed();
    routes();
    puts("PASS DP-01: RPC, binary boundaries, recovery, malformed fragments, routes");
    return 0;
}
