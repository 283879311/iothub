#pragma once

#include "cJSON.h"
#include "config.h"

bool app_cmd_add_uart_config(cJSON *root, const app_config_t *cfg);
cJSON *app_cmd_build_uart_runtime(void);
