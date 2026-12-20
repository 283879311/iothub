#pragma once

#include <stdbool.h>
#include "cJSON.h"
#include "cmd_context.h"

/* Optional config.get domain. The caller owns root, including on failure. */
bool app_cmd_add_datapipe(cJSON *root);

/* Kernel handlers. NULL on success, otherwise an internal error for cmd_error. */
const char *app_cmd_uart_send(const app_cmd_context_t *ctx, const cJSON *params, cJSON **resp);
const char *app_cmd_data_loopback(const app_cmd_context_t *ctx, const cJSON *params, cJSON **resp);
