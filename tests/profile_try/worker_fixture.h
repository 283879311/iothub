/* Production async worker, job, operation and apply gate. Only radio,
 * probe, stage sink and final inner persistence are substituted. */
#include "../../main/netcheck.h"
#include "esp_log.h"
#define TAG "profile"
#define app_mqtt_resp_delivery_begin() abort()
#define app_mqtt_wait_resp_delivery() abort()
#define app_wifi_set_active_operation(x) ((void)(x))
#define app_wifi_clear_active_operation(x) ((void)(x))
#define app_cmd_secure_wipe(p,n) memset(p,0,n)

static app_wifi_try_result_t app_wifi_try_candidate(const char *ssid,const char *pw,
        uint32_t ms,bool local,app_wifi_trial_info_t *info)
{
    if (scenario < 4) for (;;) usleep(10000);
    assert(!strcmp(ssid,profile.ssid) && !strcmp(pw,profile.password) && ms==15000);
    assert(local == (scenario!=9 && scenario!=10 && scenario!=12));
    if (scenario==6) return APP_WIFI_TRY_WRONG_PASSWORD;
    info->associated = true;
    if (scenario==7) return APP_WIFI_TRY_TIMEOUT;
    info->gen = 71;
    info->has_ip = true;
    return scenario==8 ? APP_WIFI_TRY_IP_CONFLICT : APP_WIFI_TRY_OK;
}

bool app_netcheck_read_done(uint32_t gen,app_netcheck_result_t *out)
{
    assert(gen==71 && (scenario==9 || scenario==10 || scenario==12));
    out->gen=gen;
    out->outcome=scenario==10 ? APP_NETCHECK_OUT_OK :
                 scenario==9 ? APP_NETCHECK_OUT_FAIL_INTERNET : APP_NETCHECK_OUT_FAIL_MQTT;
    strcpy(out->stage,scenario==9 ? "internet" : "mqtt");
    out->probe.mqtt=scenario==10 ? NC_OK : scenario==12 ? NC_REJECTED : NC_UNCHECKED;
    return true;
}

static void app_cmd_net_stage_snap_put(const char *id,bool w,bool ip,bool nv,bool mc,
                                      bool local,uint32_t gen,app_probe_t probe)
{
    assert(id && w==(scenario!=6) && ip==(scenario!=6 && scenario!=7));
    assert(nv==(scenario==10) && mc==(scenario==10));
    assert(!local || probe.mqtt==NC_UNCHECKED);
    assert(!ip || gen==71);
}
