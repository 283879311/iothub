#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "config.h"
#include "../../main/netcheck.h"
#include "cJSON.h"

static app_config_t s_config;
static wifi_runtime_t s_wifi;
static int64_t now = 100, s_sta_connected_at_ms, s_wifi_connecting_since_ms;
static int64_t s_wifi_rt_retry_at_ms, s_wifi_startup_retry_at_ms, s_wifi_ble_fast_retry_at_ms;
static bool s_profiles_empty, s_wifi_sta_connecting, s_wifi_auto_connect_suspended;
static bool s_wifi_ble_was_connected, s_wifi_formal_only_pending, s_wifi_fast_path_pending;
static bool s_wifi_rt_armed = true, ble = true, tb = true;
static unsigned s_wifi_profile_count, s_wifi_attempted_mask, s_wifi_rt_retry_step;
static unsigned s_wifi_rt_retry_cycle, s_wifi_ble_fast_cycle, requests, disconnects;
static void *s_wifi_connect_task;
static const char *s_disconnect_intent;
static uint32_t s_intent_gen;

#define app_wifi_runtime_lock() ((void)0)
#define app_wifi_runtime_unlock() ((void)0)
#define app_wifi_profiles_lock() ((void)0)
#define app_wifi_profiles_unlock() ((void)0)
#define app_config_lock() ((void)0)
#define app_config_unlock() ((void)0)
#define ESP_LOGD(...) ((void)0)
#define ESP_LOGI(...) ((void)0)
#define ESP_LOGW(...) ((void)0)
#define app_wifi_now_ms() now
#define app_wifi_link_generation() s_wifi.link_gen
#define app_wifi_tryconnect_is_active() false
#define app_ble_gatts_connected() ble
#define app_wifi_claim_auto(tag) (!s_wifi_auto_connect_suspended)
#define APP_WIFI_OWNER_ACT_ACCEPT 1
#define app_wifi_owner_release(...) ((void)0)
#define app_wifi_owner_monitor_tick() ((void)0)
#define esp_wifi_disconnect() (++disconnects)
#define app_wifi_schedule_connect_task(...) (++requests)
#define app_wifi_stop_startup_connect_window() (s_wifi.startup_connect_active=false)
#define app_wifi_handle_startup_sta_failure(...) assert(0)
#define app_copy_string(dst,n,v) snprintf(dst,n,"%s",v)
#define app_mqtt_is_thingsboard_backend() tb
#define vTaskDelay(t) return /* advance one monitor pass per call */
void app_netcheck_cancel(uint32_t gen) { (void)gen; }
bool app_netcheck_read_done(uint32_t gen, app_netcheck_result_t *p)
{
    if (gen != 7) return false;
    p->probe.tcp = NC_TIMEOUT;
    p->probe.timeouts = 3;
    return true;
}
#include "monitor.inc"

static void tick(void) { app_wifi_boot_monitor_task_fn(NULL); }
static void check_attributes(const char *actual, int index)
{
    app_mqtt_wifi_snap_t snap;
    app_mqtt_wifi_snapshot(&snap);
    cJSON *root = cJSON_CreateObject();
    fields(root, s_config, snap);
    assert(!strcmp(cJSON_GetObjectItem(root,"sta_ssid")->valuestring,"A"));
    if (tb) {
        assert(!strcmp(cJSON_GetObjectItem(root,"connected_ssid")->valuestring,actual));
        assert(cJSON_GetObjectItem(root,"connected_profile")->valueint == index);
    } else {
        assert(!cJSON_GetObjectItem(root,"connected_ssid"));
    }
    cJSON_Delete(root);
}

int main(void)
{
    (void)APP_WIFI_STA_STARTUP_TIMEOUT_MS;
    s_config.net_mode = NET_MODE_STA;
    s_wifi.startup_connect_active = true;
    s_profiles_empty = true;
    for (unsigned i=0; i<180; i++) { tick(); now += 1000; }
    assert(!requests && !strcmp(s_wifi.retry.mode,"waiting_config") && !s_wifi.retry.due_ms);
    s_profiles_empty = false;
    strcpy(s_config.sta_ssid,"A");
    s_wifi_profile_count = 1;
    tick();
    assert(!s_wifi.retry.fallback_allowed && s_wifi.retry.due_ms == now+120000);
    now += 120000;
    tick();
    assert(requests == 1 && s_wifi_formal_only_pending);
    s_wifi_profile_count = 2;
    s_config.sta_use_static = 1;
    tick();
    assert(!s_wifi.retry.fallback_allowed && requests == 1);
    s_config.sta_use_static = 0;
    s_wifi_attempted_mask = 1;
    tick();
    assert(requests == 2 && !s_wifi_fast_path_pending && !s_wifi_formal_only_pending);
    assert(s_wifi.retry.fallback_allowed && s_wifi.retry.due_ms == now+5000);
    s_wifi.sta_connected = true;
    s_sta_connected_at_ms = now;
    now += 15001;
    s_wifi_auto_connect_suspended = true;
    tick();
    assert(!disconnects && !s_wifi.retry.fallback_allowed);
    s_wifi_auto_connect_suspended = false;
    tick();
    assert(disconnects == 1 && !strcmp(s_disconnect_intent,"dhcp_timeout"));
    app_wifi_record_loss(8);
    assert(!strcmp(s_wifi.last_link.trigger,"dhcp_timeout"));
    puts("PASS WIFI-02 empty wait, BLE retry/backoff, static pin, multi-profile scan and DHCP timeout");
    s_wifi.sta_connected = s_wifi.sta_has_ip = true;
    s_wifi.link_gen = 7;
    strcpy(s_wifi.connected_ssid,"B");
    s_wifi.connected_profile = 1;
    s_wifi_profile_count = 1;
    app_wifi_netcheck_on_result(7,false,"internet");
    app_wifi_netcheck_on_result(6,true,"mqtt");
    now += 300000;
    tick();
    assert(!s_wifi.net_verified && s_wifi.sta_has_ip && disconnects == 1 && requests == 2);
    app_wifi_netcheck_on_result(7,false,"mqtt");
    tick();
    assert(s_wifi.sta_connected && disconnects == 1 && !s_wifi.retry.due_ms);
    check_attributes("B",1);
    app_wifi_mark_disconnect("user_reconnect");
    app_wifi_record_loss(8);
    assert(!s_wifi.sta_connected && !s_wifi.sta_has_ip && s_wifi.last_link.reason == 8);
    check_attributes("",-1);
    s_wifi.sta_connected = s_wifi.sta_has_ip = true;
    s_wifi.link_gen++;
    strcpy(s_wifi.connected_ssid,"A");
    s_wifi.connected_profile = 0;
    app_wifi_netcheck_on_result(s_wifi.link_gen,true,"mqtt");
    assert(s_wifi.net_verified && s_wifi.last_link.generation == 7);
    assert(!strcmp(s_wifi.last_link.trigger,"user_reconnect") &&
           s_wifi.last_link.probe.tcp == NC_TIMEOUT && s_wifi.last_link.probe.timeouts == 3);
    check_attributes("A",0);
    tb = false;
    check_attributes("A",0);
    puts("PASS WIFI-02 broker loss keeps LAN, stale verdict, last link and TB A/B/disconnected/A");
}
