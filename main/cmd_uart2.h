#pragma once
#include "cmd_context.h"
#include "cJSON.h"

/* Authenticated control plane only. No data_pipe port or background reader. */
const char *app_cmd_uart2(const app_cmd_context_t *ctx, const char *method,
                          const cJSON *args, cJSON **result);
