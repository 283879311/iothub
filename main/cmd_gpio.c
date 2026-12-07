#include <stddef.h>

#include "cmd_gpio.h"

static void app_cmd_gpio_clear_changed(bool *relay_changed, bool *led_changed)
{
    if (relay_changed != NULL) {
        *relay_changed = false;
    }
    if (led_changed != NULL) {
        *led_changed = false;
    }
}

esp_err_t app_cmd_gpio_apply(bool set_relay, bool relay_on,
                             bool set_led, bool led_on,
                             app_io_source_t source,
                             bool *relay_changed, bool *led_changed)
{
    app_io_state_t before;
    app_io_state_t after;
    esp_err_t err;

    app_cmd_gpio_clear_changed(relay_changed, led_changed);
    app_io_get_state(&before);
    err = app_io_set_outputs(set_relay, relay_on, set_led, led_on, source);
    if (err != ESP_OK) {
        return err;
    }
    app_io_get_state(&after);
    if (relay_changed != NULL) {
        *relay_changed = before.relay_on != after.relay_on;
    }
    if (led_changed != NULL) {
        *led_changed = before.led_on != after.led_on;
    }
    return ESP_OK;
}

esp_err_t app_cmd_gpio_toggle(bool relay, app_io_source_t source,
                              bool *changed)
{
    app_io_state_t before;
    bool relay_changed = false;
    bool led_changed = false;
    esp_err_t err;

    if (changed != NULL) {
        *changed = false;
    }
    app_io_get_state(&before);
    if (relay) {
        err = app_cmd_gpio_apply(true, !before.relay_on, false, false, source,
                                 &relay_changed, &led_changed);
    } else {
        err = app_cmd_gpio_apply(false, false, true, !before.led_on, source,
                                 &relay_changed, &led_changed);
    }
    if (err != ESP_OK) {
        return err;
    }
    if (changed != NULL) {
        *changed = relay ? relay_changed : led_changed;
    }
    return ESP_OK;
}
