#pragma once
#include <stdbool.h>
#include <stdint.h>
typedef struct {
    void *client;
    bool connected;
    uint32_t connected_gen;
    bool fatal_error;
} app_mqtt_state_t;
extern app_mqtt_state_t s_mqtt;
void app_mqtt_lock(void);
void app_mqtt_unlock(void);
void app_mqtt_poke_restart(void);
