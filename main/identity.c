#include <stdio.h>
#include <string.h>

#include "esp_check.h"
#include "esp_mac.h"

#include "common.h"
#include "config.h"
#include "constants.h"
#include "identity.h"

/* Full BLE default and device_id share the STA MAC suffix. Keep the old
 * default only for matching this device during configuration load. */
static const char *APP_HOSTNAME_PREFIX = "IotHub-";
static const char *APP_LEGACY_BLE_PREFIX = "IotHubBLE-";
static char s_app_hostname[16] = "";
static char s_legacy_ble_name[sizeof("IotHubBLE-FFFF")] = "";
static bool s_app_identity_ready = false;

extern app_config_t s_config;

static void app_init_identity_names(void)
{
    uint8_t mac[6];

    if (s_app_identity_ready) {
        return;
    }

    ESP_ERROR_CHECK(esp_read_mac(mac, ESP_MAC_WIFI_STA));
    snprintf(s_app_hostname, sizeof(s_app_hostname), "%s%02X%02X",
             APP_HOSTNAME_PREFIX, mac[4], mac[5]);
    snprintf(s_legacy_ble_name, sizeof(s_legacy_ble_name), "%s%02X%02X",
             APP_LEGACY_BLE_PREFIX, mac[4], mac[5]);
    s_app_identity_ready = true;
}

const char *app_get_hostname(void)
{
    app_init_identity_names();
    return s_app_hostname;
}

bool app_bt_device_name_is_managed(const char *name)
{
    app_init_identity_names();

    return name == NULL ||
           name[0] == '\0' ||
           strcmp(name, "iothub-bt") == 0 ||
           strcmp(name, s_legacy_ble_name) == 0 ||
           strcmp(name, s_app_hostname) == 0;
}

void app_set_managed_bt_device_name(void)
{
    app_init_identity_names();
    app_copy_string(s_config.bt_device_name, sizeof(s_config.bt_device_name),
                    s_app_hostname);
}

void app_refresh_managed_identity_fields(void)
{
    if (app_bt_device_name_is_managed(s_config.bt_device_name)) {
        app_set_managed_bt_device_name();
    }
}
