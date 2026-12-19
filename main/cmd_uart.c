#include "cmd_uart.h"
#include "state.h"
#include "uart.h"

bool app_cmd_add_uart_config(cJSON *root, const app_config_t *cfg)
{
    cJSON *section = cJSON_AddObjectToObject(root, "uart");
    const char *parity = cfg->uart_parity_mode == UART_PARITY_EVEN ? "even" :
                         cfg->uart_parity_mode == UART_PARITY_ODD ? "odd" : "none";
    return section &&
           cJSON_AddNumberToObject(section, "uart_baudrate", cfg->uart_baudrate) &&
           cJSON_AddNumberToObject(section, "uart_data_bits", cfg->uart_data_bits) &&
           cJSON_AddNumberToObject(section, "uart_stop_bits", cfg->uart_stop_bits) &&
           cJSON_AddStringToObject(section, "uart_parity_mode", parity) &&
           cJSON_AddNumberToObject(section, "uart_rx_gpio", app_uart_rx_gpio()) &&
           cJSON_AddNumberToObject(section, "uart_tx_gpio", app_uart_tx_gpio());
}

static bool add_params(cJSON *object, const app_uart_params_t *params)
{
    char frame[16];
    app_uart_build_frame(frame, sizeof(frame), params->data_bits, params->parity, params->stop_bits);
    return object &&
           cJSON_AddNumberToObject(object, "baudrate", params->baudrate) &&
           cJSON_AddNumberToObject(object, "data_bits", params->data_bits) &&
           cJSON_AddNumberToObject(object, "stop_bits", params->stop_bits) &&
           cJSON_AddNumberToObject(object, "parity", params->parity) &&
           cJSON_AddStringToObject(object, "frame", frame);
}

cJSON *app_cmd_build_uart_runtime(void)
{
    /* 保留顶层字段的保存值语义。active 仅读取驱动，不用配置值兜底。 */
    app_uart_status_t st;
    bool runtime_ok = app_uart_get_status(&st);
    app_uart_params_t saved = app_uart_saved_params();
    cJSON *root = cJSON_CreateObject();
    if (!root || !cJSON_AddBoolToObject(root, "runtime_available", runtime_ok) ||
        !add_params(root, &saved) ||
        !cJSON_AddNumberToObject(root, "rx_pin", UART_RX_GPIO) ||
        !cJSON_AddNumberToObject(root, "tx_pin", UART_TX_GPIO)) {
        goto fail;
    }
    if (runtime_ok && st.active_valid) {
        if (!add_params(cJSON_AddObjectToObject(root, "active"), &st.active)) {
            goto fail;
        }
    } else if (!cJSON_AddNullToObject(root, "active")) {
        goto fail;
    }
    if (runtime_ok &&
        (!cJSON_AddBoolToObject(root, "driver_installed", st.driver_installed) ||
         !cJSON_AddNumberToObject(root, "rx_sequence", st.rx_sequence) ||
         !cJSON_AddNumberToObject(root, "tx_sequence", st.tx_sequence) ||
         !cJSON_AddNumberToObject(root, "last_bytes_sent", st.last_bytes_sent) ||
         !cJSON_AddNumberToObject(root, "last_send_at_ms", (double)st.last_send_at_ms) ||
         !cJSON_AddStringToObject(root, "last_apply_error", st.last_apply_error) ||
         !cJSON_AddStringToObject(root, "last_tx_encoding", st.last_tx_encoding) ||
         !cJSON_AddStringToObject(root, "last_tx_preview", st.last_tx_preview))) {
        goto fail;
    }
    return root;
fail:
    cJSON_Delete(root);
    return NULL;
}
