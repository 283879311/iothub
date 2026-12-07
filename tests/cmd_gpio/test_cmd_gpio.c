#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "cmd_gpio.h"

static app_io_state_t s_state;
static app_io_source_t s_last_source;
static bool s_fail;
static int s_set_calls;
static bool s_req_set_relay;
static bool s_req_relay_on;
static bool s_req_set_led;
static bool s_req_led_on;
static int s_failures;

static void report(const char *name, bool ok)
{
    printf("%s=%s\n", name, ok ? "PASS" : "FAIL");
    if (!ok) {
        s_failures++;
    }
}

void app_io_get_state(app_io_state_t *out)
{
    *out = s_state;
}

esp_err_t app_io_set_outputs(bool set_relay, bool relay_on,
                             bool set_led, bool led_on,
                             app_io_source_t source)
{
    s_set_calls++;
    s_last_source = source;
    s_req_set_relay = set_relay;
    s_req_relay_on = relay_on;
    s_req_set_led = set_led;
    s_req_led_on = led_on;
    if (s_fail) {
        return ESP_FAIL;
    }
    if (set_relay) {
        s_state.relay_on = relay_on;
    }
    if (set_led) {
        s_state.led_on = led_on;
    }
    return ESP_OK;
}

static void reset_fixture(bool relay_on, bool led_on)
{
    memset(&s_state, 0, sizeof(s_state));
    s_state.relay_on = relay_on;
    s_state.led_on = led_on;
    s_last_source = APP_IO_SOURCE_BOOT;
    s_fail = false;
    s_set_calls = 0;
    s_req_set_relay = s_req_relay_on = false;
    s_req_set_led = s_req_led_on = false;
}

int main(void)
{
    bool relay_changed = false;
    bool led_changed = false;
    bool changed = false;

    reset_fixture(false, true);
    report("APPLY_RELAY",
           app_cmd_gpio_apply(true, true, false, false, APP_IO_SOURCE_BLE,
                              &relay_changed, &led_changed) == ESP_OK &&
               relay_changed && !led_changed && s_set_calls == 1 &&
               s_last_source == APP_IO_SOURCE_BLE &&
               s_req_set_relay && s_req_relay_on &&
               !s_req_set_led && !s_req_led_on);

    reset_fixture(true, false);
    report("APPLY_BOTH_PARTIAL_CHANGE",
           app_cmd_gpio_apply(true, true, true, true, APP_IO_SOURCE_MQTT,
                              &relay_changed, &led_changed) == ESP_OK &&
               !relay_changed && led_changed);

    reset_fixture(false, false);
    report("APPLY_NO_CHANGE",
           app_cmd_gpio_apply(true, false, true, false, APP_IO_SOURCE_BLE,
                              &relay_changed, &led_changed) == ESP_OK &&
               !relay_changed && !led_changed);

    reset_fixture(true, false);
    s_fail = true;
    report("APPLY_ERROR_CLEARS_CHANGED",
           app_cmd_gpio_apply(true, false, false, false, APP_IO_SOURCE_BLE,
                              &relay_changed, &led_changed) == ESP_FAIL &&
               !relay_changed && !led_changed);

    reset_fixture(false, true);
    report("TOGGLE_RELAY",
           app_cmd_gpio_toggle(true, APP_IO_SOURCE_BLE, &changed) == ESP_OK &&
               changed && s_state.relay_on && s_state.led_on);

    reset_fixture(true, false);
    report("TOGGLE_LED",
           app_cmd_gpio_toggle(false, APP_IO_SOURCE_BLE, &changed) == ESP_OK &&
               changed && s_state.relay_on && s_state.led_on);

    reset_fixture(true, true);
    s_fail = true;
    report("TOGGLE_ERROR",
           app_cmd_gpio_toggle(true, APP_IO_SOURCE_BLE, &changed) == ESP_FAIL &&
               !changed && s_state.relay_on && s_state.led_on);

    printf("RESULT: %s (%d failures)\n", s_failures == 0 ? "PASS" : "FAIL",
           s_failures);
    return s_failures == 0 ? 0 : 1;
}
