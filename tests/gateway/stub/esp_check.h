#pragma once
#define ESP_RETURN_ON_ERROR(expr, tag, ...) do { \
    (void)(tag); esp_err_t result = (expr); if (result != ESP_OK) return result; \
} while (0)
