#include <stdbool.h>
#include <stdio.h>

#include "mqtt_event.h"

static int g_failures;

static void report(const char *name, bool ok)
{
    printf("%s=%s\n", name, ok ? "PASS" : "FAIL");
    if (!ok) {
        g_failures++;
    }
}

static app_mqtt_error_fields_t fields(app_mqtt_event_error_type_t type,
                                      int tls_last, int tls_stack, int tls_flags,
                                      int sock_errno)
{
    app_mqtt_error_fields_t f = {
        .error_type = type,
        .tls_last_esp_err = tls_last,
        .tls_stack_err = tls_stack,
        .tls_cert_verify_flags = tls_flags,
        .sock_errno = sock_errno,
    };
    return f;
}

static bool class_is(const app_mqtt_error_fields_t *f, app_mqtt_error_class_t want)
{
    return app_mqtt_classify_error(f) == want;
}

int main(void)
{
    app_mqtt_error_fields_t f;
    int a = 1;
    int b = 2;

    report("CURRENT_EQUAL", app_mqtt_event_is_current(&a, &a));
    report("STALE_DIFFERENT", !app_mqtt_event_is_current(&a, &b));
    report("STALE_NULL_EVENT", !app_mqtt_event_is_current(NULL, &a));
    report("STALE_NULL_CURRENT", !app_mqtt_event_is_current(&a, NULL));

    f = fields(APP_MQTT_EVENT_ERROR_CONNECTION_REFUSED, 0, 0, 0, 0);
    report("CLASS_BROKER_REFUSED", class_is(&f, APP_MQTT_ERROR_CLASS_BROKER_REFUSED));

    f = fields(APP_MQTT_EVENT_ERROR_TCP_TRANSPORT, -1, 0, 0, 0);
    report("CLASS_TLS_LAST", class_is(&f, APP_MQTT_ERROR_CLASS_TLS_ERROR));
    f = fields(APP_MQTT_EVENT_ERROR_TCP_TRANSPORT, 0, -1, 0, 0);
    report("CLASS_TLS_STACK", class_is(&f, APP_MQTT_ERROR_CLASS_TLS_ERROR));
    f = fields(APP_MQTT_EVENT_ERROR_TCP_TRANSPORT, 0, 0, 1, 0);
    report("CLASS_TLS_FLAGS", class_is(&f, APP_MQTT_ERROR_CLASS_TLS_ERROR));

    f = fields(APP_MQTT_EVENT_ERROR_TCP_TRANSPORT, 0, 0, 0, 104);
    report("CLASS_SOCKET", class_is(&f, APP_MQTT_ERROR_CLASS_SOCKET_ERROR));

    f = fields(APP_MQTT_EVENT_ERROR_TCP_TRANSPORT, 0, 0, 0, 0);
    report("CLASS_EOF_UNSPECIFIED",
           class_is(&f, APP_MQTT_ERROR_CLASS_TRANSPORT_CLOSED_UNSPECIFIED));

    f = fields(APP_MQTT_EVENT_ERROR_SUBSCRIBE_FAILED, 0, 0, 0, 0);
    report("CLASS_SUBSCRIBE", class_is(&f, APP_MQTT_ERROR_CLASS_SUBSCRIBE_FAILED));

    f = fields(APP_MQTT_EVENT_ERROR_OTHER, 0, 0, 0, 0);
    report("CLASS_OTHER", class_is(&f, APP_MQTT_ERROR_CLASS_OTHER));
    report("CLASS_NULL", app_mqtt_classify_error(NULL) == APP_MQTT_ERROR_CLASS_OTHER);

    report("NAME_EOF",
           app_mqtt_error_class_name(APP_MQTT_ERROR_CLASS_TRANSPORT_CLOSED_UNSPECIFIED) != NULL);
    report("NAME_BROKER",
           app_mqtt_error_class_name(APP_MQTT_ERROR_CLASS_BROKER_REFUSED) != NULL);

    printf("RESULT: %s (%d failures)\n", g_failures == 0 ? "PASS" : "FAIL",
           g_failures);
    return g_failures == 0 ? 0 : 1;
}
