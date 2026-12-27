#pragma once

#include <stdbool.h>
#include <stddef.h>

#define APP_MQTT_TB_RPC_PREFIX "v1/devices/me/rpc/request/"
#define APP_MQTT_BINDING_RESPONSE "v1/devices/me/attributes/response/"
#define APP_MQTT_CUSTOM_RPC "iothub/rpc"

typedef enum {
    APP_MQTT_ROUTE_IGNORE,
    APP_MQTT_ROUTE_RPC,
    APP_MQTT_ROUTE_ATTRIBUTES,
    APP_MQTT_ROUTE_DATA,
    APP_MQTT_ROUTE_BINDING,
} app_mqtt_route_t;

app_mqtt_route_t app_mqtt_rx_route(const char *topic, bool thingsboard,
                                   const char *data_down_topic);

/* One serialized ESP-MQTT event stream. Event pointers expire on return. */
typedef struct {
    const char *topic;
    int topic_len;
    const char *data;
    int data_len;
    int offset;
    int total;
    int msg_id;
} app_mqtt_fragment_t;

typedef struct {
    char topic[96];
    int total;        /* zero when idle */
    int received;
    int msg_id;
} app_mqtt_rx_t;

typedef enum {
    APP_MQTT_RX_DROP,
    APP_MQTT_RX_MORE,
    APP_MQTT_RX_COMPLETE,
} app_mqtt_rx_result_t;

void app_mqtt_rx_reset(app_mqtt_rx_t *rx);

/* Reuse the same payload storage throughout a publish. Only COMPLETE exposes
 * rx->topic and payload[0..part->total), valid until the next call/reset.
 * The spare terminator is for JSON; binary callers must use the byte count. */
app_mqtt_rx_result_t app_mqtt_rx_push(app_mqtt_rx_t *rx, const app_mqtt_fragment_t *part,
                                      char *payload, size_t capacity);
