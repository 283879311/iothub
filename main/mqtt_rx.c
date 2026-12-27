#include "mqtt_rx.h"

#include <string.h>

void app_mqtt_rx_reset(app_mqtt_rx_t *rx)
{
    rx->total = 0;
    rx->received = 0;
    rx->topic[0] = '\0';
}

app_mqtt_rx_result_t app_mqtt_rx_push(app_mqtt_rx_t *rx, const app_mqtt_fragment_t *part,
                                      char *payload, size_t capacity)
{
    if (part->total <= 0 || (size_t)part->total >= capacity ||
        part->offset < 0 || part->offset > part->total ||
        part->data_len < 0 || part->data_len > part->total - part->offset ||
        (part->data_len > 0 && !part->data) ||
        part->topic_len < 0 || (size_t)part->topic_len >= sizeof(rx->topic) ||
        (part->topic_len > 0 && !part->topic)) {
        goto drop;
    }

    /* A header may fill the first read. Its first topic-less continuation
     * then also starts at offset zero. A fresh topic supersedes any prefix. */
    if (part->offset == 0 && part->topic_len > 0) {
        memcpy(rx->topic, part->topic, part->topic_len);
        rx->topic[part->topic_len] = '\0';
        rx->received = 0;
        rx->total = part->total;
        rx->msg_id = part->msg_id;
    } else if (rx->total != part->total || rx->received != part->offset ||
               rx->msg_id != part->msg_id || part->data_len == 0 ||
               (part->topic_len > 0 &&
                (strlen(rx->topic) != (size_t)part->topic_len ||
                 memcmp(rx->topic, part->topic, part->topic_len) != 0))) {
        goto drop;
    }

    if (part->data_len > 0) {
        memcpy(payload + rx->received, part->data, part->data_len);
        rx->received += part->data_len;
    }
    if (rx->received < rx->total) {
        return APP_MQTT_RX_MORE;
    }
    payload[rx->received] = '\0';
    rx->total = 0;
    return APP_MQTT_RX_COMPLETE;

drop:
    app_mqtt_rx_reset(rx);
    return APP_MQTT_RX_DROP;
}

/* Classify only after the complete publish has been assembled. No default
 * command route: raw bytes and unrelated topics never enter the v1 parser. */
app_mqtt_route_t app_mqtt_rx_route(const char *topic, bool thingsboard,
                                   const char *data_down_topic)
{
    if (thingsboard) {
        /* 初始快照可能仍是上次下发的串口指令。只路由实时属性事件。 */
        if (strcmp(topic, "v1/devices/me/attributes") == 0) {
            return APP_MQTT_ROUTE_ATTRIBUTES;
        }
        if (strncmp(topic, APP_MQTT_BINDING_RESPONSE, sizeof(APP_MQTT_BINDING_RESPONSE) - 1) == 0) {
            return APP_MQTT_ROUTE_BINDING;
        }
        if (strncmp(topic, APP_MQTT_TB_RPC_PREFIX, sizeof(APP_MQTT_TB_RPC_PREFIX) - 1) == 0) {
            return APP_MQTT_ROUTE_RPC;
        }
    } else {
        if (strcmp(topic, APP_MQTT_CUSTOM_RPC) == 0) {
            return APP_MQTT_ROUTE_RPC;
        }
        if (*data_down_topic && strcmp(topic, data_down_topic) == 0) {
            return APP_MQTT_ROUTE_DATA;
        }
    }
    return APP_MQTT_ROUTE_IGNORE;
}
