#pragma once

#include <stdbool.h>

#include "esp_err.h"

#include "state.h"

/* CMD-09:共享 GPIO 输出执行路径。
 * set_* 为 false 表示保持该路不变；changed_* 返回本次实际变化。
 * 调用方仍负责 cJSON 响应和错误映射，helper 不分配 cJSON。 */
esp_err_t app_cmd_gpio_apply(bool set_relay, bool relay_on,
                             bool set_led, bool led_on,
                             app_io_source_t source,
                             bool *relay_changed, bool *led_changed);

/* 反转指定输出；另一路保持。 */
esp_err_t app_cmd_gpio_toggle(bool relay, app_io_source_t source,
                              bool *changed);
