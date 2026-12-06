#pragma once
#include <stdint.h>
typedef struct {
    char mqtt_host[64];
    uint16_t mqtt_port;
} app_config_t;
extern app_config_t s_config;
void app_config_lock(void);
void app_config_unlock(void);
