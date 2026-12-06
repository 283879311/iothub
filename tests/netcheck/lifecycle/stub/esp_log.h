#pragma once
void host_log_sink(const char *tag, const char *fmt, ...);
#define ESP_LOGE(tag, fmt, ...) host_log_sink(tag, fmt, ##__VA_ARGS__)
#define ESP_LOGW(tag, fmt, ...) host_log_sink(tag, fmt, ##__VA_ARGS__)
#define ESP_LOGI(tag, fmt, ...) host_log_sink(tag, fmt, ##__VA_ARGS__)
#define ESP_LOGD(tag, fmt, ...) host_log_sink(tag, fmt, ##__VA_ARGS__)
