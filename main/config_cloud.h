#pragma once

#include "cJSON.h"
#include "config.h"
#ifdef ESP_PLATFORM
#include "sdkconfig.h"
#endif
#if defined(CONFIG_APP_TB_TEST_BINDING) && CONFIG_APP_TB_TEST_BINDING
#define APP_CLOUD_TEST 1
void app_cloud_clear_grant(void);
cJSON *app_cloud_bind(bool factory_password, bool connected);
#else
#define APP_CLOUD_TEST 0
#endif


#if defined(CONFIG_APP_TB_DEVICE_BINDING) && CONFIG_APP_TB_DEVICE_BINDING
#define APP_CLOUD_DEVICE 1
cJSON *app_cloud_bind_device(const app_config_t *cfg, bool factory_password, bool connected);
void app_cloud_wait_for_sync(void);
#else
#define APP_CLOUD_DEVICE 0
#endif

/* Derived, read-only ThingsBoard binding. The config lock protects all state.
 * The *_locked entry points are called while copying or committing config. */
void app_cloud_load_locked(const app_config_t *cfg);
void app_cloud_changed_locked(const app_config_t *cfg);
uint32_t app_cloud_generation_locked(void);
bool app_cloud_add_locked(cJSON *root);
void app_cloud_accept(uint32_t generation, const cJSON *response);
