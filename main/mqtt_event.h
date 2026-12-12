#pragma once

#include <stdbool.h>

/* MQTT event identity and error classification.
 * Pure helpers; no ESP-IDF or MQTT client dependency, so Host tests can
 * cover the decision rules independently of the event loop. */

typedef enum {
    APP_MQTT_EVENT_ERROR_OTHER = 0,
    APP_MQTT_EVENT_ERROR_TCP_TRANSPORT,
    APP_MQTT_EVENT_ERROR_CONNECTION_REFUSED,
    APP_MQTT_EVENT_ERROR_SUBSCRIBE_FAILED,
} app_mqtt_event_error_type_t;

typedef enum {
    APP_MQTT_ERROR_CLASS_OTHER = 0,
    APP_MQTT_ERROR_CLASS_BROKER_REFUSED,
    APP_MQTT_ERROR_CLASS_TLS_ERROR,
    APP_MQTT_ERROR_CLASS_SOCKET_ERROR,
    APP_MQTT_ERROR_CLASS_TRANSPORT_CLOSED_UNSPECIFIED,
    APP_MQTT_ERROR_CLASS_SUBSCRIBE_FAILED,
} app_mqtt_error_class_t;

typedef struct {
    app_mqtt_event_error_type_t error_type;
    int connect_return_code;
    int tls_last_esp_err;
    int tls_stack_err;
    int tls_cert_verify_flags;
    int sock_errno;
} app_mqtt_error_fields_t;

/* Event client identity: null never matches. */
bool app_mqtt_event_is_current(const void *event_client, const void *current_client);

/* Classify an ERROR event without claiming more than the fields can prove. */
app_mqtt_error_class_t app_mqtt_classify_error(const app_mqtt_error_fields_t *fields);
const char *app_mqtt_error_class_name(app_mqtt_error_class_t cls);
