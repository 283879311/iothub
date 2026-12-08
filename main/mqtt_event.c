#include <stddef.h>

#include "mqtt_event.h"

bool app_mqtt_event_is_current(const void *event_client, const void *current_client)
{
    return event_client != NULL && current_client != NULL &&
           event_client == current_client;
}

app_mqtt_error_class_t app_mqtt_classify_error(const app_mqtt_error_fields_t *fields)
{
    if (fields == NULL) {
        return APP_MQTT_ERROR_CLASS_OTHER;
    }
    if (fields->error_type == APP_MQTT_EVENT_ERROR_CONNECTION_REFUSED) {
        return APP_MQTT_ERROR_CLASS_BROKER_REFUSED;
    }
    if (fields->error_type == APP_MQTT_EVENT_ERROR_SUBSCRIBE_FAILED) {
        return APP_MQTT_ERROR_CLASS_SUBSCRIBE_FAILED;
    }
    if (fields->error_type != APP_MQTT_EVENT_ERROR_TCP_TRANSPORT) {
        return APP_MQTT_ERROR_CLASS_OTHER;
    }
    if (fields->tls_last_esp_err != 0 || fields->tls_stack_err != 0 ||
        fields->tls_cert_verify_flags != 0) {
        return APP_MQTT_ERROR_CLASS_TLS_ERROR;
    }
    if (fields->sock_errno != 0) {
        return APP_MQTT_ERROR_CLASS_SOCKET_ERROR;
    }
    /* FIN/EOF with no TLS or socket detail: do not call this broker_closed. */
    return APP_MQTT_ERROR_CLASS_TRANSPORT_CLOSED_UNSPECIFIED;
}

const char *app_mqtt_error_class_name(app_mqtt_error_class_t cls)
{
    switch (cls) {
    case APP_MQTT_ERROR_CLASS_BROKER_REFUSED:             return "broker_refused";
    case APP_MQTT_ERROR_CLASS_TLS_ERROR:                  return "tls_error";
    case APP_MQTT_ERROR_CLASS_SOCKET_ERROR:               return "socket_error";
    case APP_MQTT_ERROR_CLASS_TRANSPORT_CLOSED_UNSPECIFIED:
        return "transport_closed_unspecified";
    case APP_MQTT_ERROR_CLASS_SUBSCRIBE_FAILED:            return "subscribe_failed";
    case APP_MQTT_ERROR_CLASS_OTHER:
    default:                                               return "other";
    }
}
