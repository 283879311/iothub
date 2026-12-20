#include "cmd_data_routes.h"
#include "data_pipe.h"
#include "uart.h"

static bool add_masks(cJSON *parent, const char *name, const uint32_t *masks)
{
    cJSON *object = cJSON_AddObjectToObject(parent, name);
    return object &&
           cJSON_AddNumberToObject(object, "data_route_uart1", masks[DATA_PORT_UART1]) &&
           cJSON_AddNumberToObject(object, "data_route_ble", masks[DATA_PORT_BLE]) &&
           cJSON_AddNumberToObject(object, "data_route_mqtt", masks[DATA_PORT_MQTT]);
}

bool app_cmd_add_datapipe(cJSON *root)
{
    data_pipe_routes_t routes;
    data_pipe_get_routes(&routes);
    cJSON *object = cJSON_AddObjectToObject(root, "datapipe");
    return object &&
           add_masks(object, "saved", routes.saved) &&
           add_masks(object, "effective", routes.effective) &&
           cJSON_AddBoolToObject(object, "loopback", routes.loopback) &&
           cJSON_AddBoolToObject(object, "mqtt_exclusive", routes.mqtt_exclusive);
}

const char *app_cmd_uart_send(const app_cmd_context_t *ctx, const cJSON *params, cJSON **resp)
{
    if (ctx->source != APP_CMD_SOURCE_BLE) {
        return "guard_rejected";
    }
    const cJSON *enc = cJSON_GetObjectItemCaseSensitive(params, "encoding");
    const cJSON *data = cJSON_GetObjectItemCaseSensitive(params, "data");
    if (!cJSON_IsString(data) || !data->valuestring) {
        return "params_required";
    }
    if (!data_pipe_uart_command_allowed()) {
        return "uart_mqtt_exclusive";
    }
    unsigned sent = 0;
    esp_err_t err = app_uart_send_data(cJSON_IsString(enc) ? enc->valuestring : "text",
                                       data->valuestring, &sent);
    if (err != ESP_OK) {
        return err == ESP_ERR_NOT_ALLOWED ? "uart_mqtt_exclusive" : "uart_send_failed";
    }
    *resp = cJSON_CreateObject();
    return *resp && cJSON_AddNumberToObject(*resp, "sent", sent) ? NULL : "out_of_memory";
}

const char *app_cmd_data_loopback(const app_cmd_context_t *ctx, const cJSON *params, cJSON **resp)
{
    if (ctx->source != APP_CMD_SOURCE_BLE) {
        return "guard_rejected";
    }
    const cJSON *item = cJSON_GetObjectItemCaseSensitive(params, "enabled");
    if (!cJSON_IsBool(item) && !cJSON_IsNumber(item)) {
        return "params_required";
    }
    bool enabled = cJSON_IsBool(item) ? cJSON_IsTrue(item) : item->valueint != 0;
    if (!data_pipe_ble_loopback(enabled, ctx->channel_epoch)) {
        return "guard_rejected";
    }
    *resp = cJSON_CreateObject();
    return *resp && cJSON_AddBoolToObject(*resp, "loopback", enabled) ? NULL : "out_of_memory";
}
