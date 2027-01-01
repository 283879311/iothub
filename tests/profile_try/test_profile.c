#define _DEFAULT_SOURCE
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/wait.h>
#include "cmd_net_adapter.h"
#include "cmd_v1.h"
#include "cmd_net_job.h"
#include "cmd_policy.h"
#include "operation_state.h"
#include "job_port_shim.h"
#include "rtos_shim.h"

#define APP_WIFI_PROFILE_MAX 5
#define NVS_READONLY 0
#define ESP_ERR_NVS_NOT_FOUND 0x1102
typedef struct { char ssid[33], password[65]; } app_wifi_profile_t;
typedef int nvs_handle_t;
static struct { bool sta_use_static; char sta_ssid[33]; } s_config = {false, "A"};
void app_config_lock(void);
void app_config_unlock(void);
static bool locked, read_fail;
static unsigned reads;
static app_wifi_profile_t profile;
static void app_wifi_profiles_lock(void) { assert(!locked); locked = true; }
static void app_wifi_profiles_unlock(void) { assert(locked); locked = false; }
static esp_err_t nvs_open(const char *ns, int mode, int *h)
{
    assert(locked && ns && mode == NVS_READONLY && app_cmd_cfg_txn_active());
    *h = 5;
    return ESP_OK;
}
static void nvs_close(int h) { assert(h == 5 && locked); }
static esp_err_t nvs_get_blob(int, const char *, void *, size_t *);
static esp_err_t app_config_load_wifi_profiles(app_wifi_profile_t *p, size_t max, size_t *n)
{
    assert(max > 0);
    if (read_fail) return ESP_FAIL;
    *p = profile;
    *n = *profile.ssid ? 1 : 0;
    return ESP_OK;
}
static cJSON *app_cmd_net_operation_status(const app_cmd_context_t *ctx, const char *id,
                                           const char **err)
{
    (void)ctx; (void)err;
    assert(app_operation_find(id));
    cJSON *obj = cJSON_CreateObject();
    cJSON_AddStringToObject(obj, "operation_id", id);
    return obj;
}
static int scenario;
static int commit_count;
#include "paths.inc"

static esp_err_t nvs_get_blob(int h, const char *key, void *dst, size_t *size)
{
    assert(locked && h == 5 && !strcmp(key, APP_WIFI_PROFILES_KEY));
    ++reads;
    if (read_fail) return ESP_FAIL;
    if (!*profile.ssid) return ESP_ERR_NVS_NOT_FOUND;
    app_wifi_profiles_blob_t *b = dst;
    assert(*size == sizeof(*b));
    *b = (app_wifi_profiles_blob_t){APP_WIFI_PROFILES_MAGIC, APP_WIFI_PROFILES_VERSION, 1, {[2] = profile}};
    return ESP_OK;
}
#define UNUSED_ADAPTER(fn) bool fn(const app_cmd_context_t *c, const cJSON *p, cJSON **r, const char **e) \
    { (void)c; (void)p; (void)r; (void)e; abort(); }
UNUSED_ADAPTER(app_cmd_net_apply_adapter)
UNUSED_ADAPTER(app_cmd_net_cancel_adapter)
esp_err_t app_cmd_execute_method(const app_cmd_context_t *c, const char *m, const cJSON *p,
                                 cJSON **r, app_cmd_result_t *out, const char **e)
{
    (void)c; (void)p; (void)out; (void)e;
    if (!strcmp(m,"network.apply")) {
        assert(c->source == APP_CMD_SOURCE_INTERNAL && app_cmd_net_job_apply_internal());
        assert(++commit_count == 1);
        if (scenario == 11) { *e = "storage_failed"; return ESP_FAIL; }
        *r = cJSON_CreateObject();
        return ESP_OK;
    }
    assert(!strcmp(m, "network.profile.list"));
    *r = list_profiles();
    return ESP_OK;
}

#define TRY "network.profile.tryconnect"
#define GET cJSON_GetObjectItemCaseSensitive
static app_cmd_context_t ble;
static cJSON *call(app_cmd_context_t ctx, const char *cmd, const char *json, const char *expected)
{
    cJSON *args = cJSON_Parse(json), *r = NULL;
    app_cmd_result_t out = {0};
    const char *err = NULL;
    assert(args);
    bool ok = app_cmd_v1_execute(&ctx, cmd, args, &r, &out, &err);
    cJSON_Delete(args);
    assert(ok == !expected && !locked);
    if (expected) assert(!r && err && !strcmp(err, expected));
    else {
        char *wire = cJSON_PrintUnformatted(r);
        assert(wire && !strstr(wire,"private-test") && !strstr(wire,"\"password\""));
        free(wire);
    }
    return r;
}
static void check(int which)
{
    scenario = which;
    job_test_port_reset();
    job_test_port_install();
    assert(app_operation_init() == ESP_OK);
    ble = app_cmd_ctx_entry(APP_CMD_SOURCE_BLE);
    const char *request = "{\"ssid\":\" Yard中 \",\"idempotency_key\":\"k\"}";
    call(ble,TRY,request,"guard_rejected");
    call(ble,"network.tryconnect","{\"ssid\":\"B\",\"password\":\"\",\"wifi_only\":true}","guard_rejected");
    ble.auth_level = APP_CMD_AUTH_LOCAL_TOKEN;
    app_cmd_context_t mqtt = app_cmd_ctx_entry(APP_CMD_SOURCE_MQTT);
    mqtt.auth_level = APP_CMD_AUTH_LOCAL_TOKEN;
    assert(app_cmd_kind(TRY) == APP_CMD_KIND_NET_TRY);
    call(mqtt,TRY,request,"guard_rejected");
    assert(app_cmd_policy_check_network(&mqtt,TRY) == APP_CMD_POLICY_FORBIDDEN);
    strcpy(profile.ssid," Yard中 ");
    if (which != 1) strcpy(profile.password,"private-test");
    cJSON *list = call(ble,"network.profile.list","{}",NULL);
    assert(cJSON_IsTrue(GET(list,"supports_tryconnect")));
    assert(cJSON_IsTrue(GET(list,"supports_wifi_only")));
    cJSON *item = cJSON_GetArrayItem(GET(list,"profiles"),0);
    assert(!strcmp(GET(item,"ssid")->valuestring, profile.ssid));
    assert(cJSON_IsBool(GET(item,"password_set")) && !!cJSON_IsTrue(GET(item,"password_set")) == (which != 1));
    cJSON_Delete(list);
    call(ble,TRY,"{\"ssid\":\"B\"}","params_required");
    call(ble,TRY,"{\"ssid\":\"B\",\"password\":null,\"idempotency_key\":\"k\"}","invalid_argument");
    call(ble,TRY,"{\"ssid\":\"123456789012345678901234567890123\",\"idempotency_key\":\"k\"}","invalid_argument");
    assert(!reads);
    s_config.sta_use_static = true;
    call(ble,TRY,request,"static_ip_pinned");
    s_config.sta_use_static = false;
    call(ble,TRY,"{\"ssid\":\" yard中 \",\"idempotency_key\":\"k\"}","not_found");
    call(ble,TRY,"{\"ssid\":\"Yard中\",\"idempotency_key\":\"k\"}","not_found");
    profile.ssid[0] = 0;
    call(ble,TRY,request,"not_found");
    strcpy(profile.ssid," Yard中 ");
    read_fail = true;
    list = call(ble,"network.profile.list","{}",NULL);
    assert(cJSON_IsFalse(GET(list,"supports_tryconnect")));
    cJSON_Delete(list);
    call(ble,TRY,request,"storage_failed");
    read_fail = false;
    assert(!app_cmd_cfg_txn_active() && !app_cmd_net_job_is_active());
    if (which == 3) {
        cJSON *remote = call(mqtt,"network.tryconnect",request,NULL);
        call(ble,TRY,request,"busy");
        call(ble,"network.tryconnect",
             "{\"ssid\":\"B\",\"idempotency_key\":\"k\",\"password\":\"\",\"wifi_only\":true}",
             "busy");
        cJSON_Delete(remote);
        return;
    }
    const char *local = "{\"ssid\":\" Yard中 \",\"idempotency_key\":\"k\",\"wifi_only\":true}";
    call(mqtt,"network.tryconnect",local,"guard_rejected");
    call(ble,TRY,"{\"ssid\":\"B\",\"wifi_only\":1,\"idempotency_key\":\"k\"}","invalid_argument");
    call(ble,TRY,"{\"ssid\":\"B\",\"wifi_only\":true,\"password\":\"\",\"idempotency_key\":\"k\"}","invalid_argument");
    if (which >= 4) {
        const char *req = which == 5 ?
            "{\"ssid\":\" Yard中 \",\"password\":\"private-test\",\"wifi_only\":true}" :
            (which == 9 || which == 10 || which == 12 ? request : local);
        job_test_set_ble_connected(true);
        cJSON *a = call(ble,which == 5 ? "network.tryconnect" : TRY,req,NULL);
        app_operation_t *op = app_operation_find(GET(a,"operation_id")->valuestring);
        app_operation_status_t st;
        for (unsigned n=0;;n++) {
            assert(n<2000 && app_operation_get_status(op,&st));
            if (st.state != APP_OP_ACCEPTED && st.state != APP_OP_CONNECTING) break;
            usleep(1000);
        }
        assert(commit_count == 0);
        const char *error = NULL;
        cJSON *out = NULL;
        if ((which>=6 && which<=9) || which==12) {
            assert(st.state == APP_OP_FAILED);
            assert(st.error == (which == 6 ? APP_OPERATION_ERR_WRONG_PASSWORD :
                which == 7 ? APP_OPERATION_ERR_TIMEOUT :
                which == 8 ? APP_OPERATION_ERR_IP_CONFLICT :
                which == 12 ? APP_OPERATION_ERR_MQTT_UNAVAILABLE :
                APP_OPERATION_ERR_INTERNET_UNVERIFIED));
            assert(!app_cmd_net_apply_async(&ble,a,&out,&error) && !commit_count);
        } else {
            assert(st.state == APP_OP_GOT_IP);
            app_cmd_net_job_snap_t snap;
            app_cmd_net_job_lock();
            app_cmd_net_job_snapshot_locked(&snap);
            app_cmd_net_job_unlock();
            assert(snap.wifi_only == (which!=10));
            assert(snap.st_wifi_connected && snap.st_ip_acquired);
            assert(snap.st_internet_verified == (which==10) && snap.st_mqtt_connected == (which==10));
            assert(!app_cmd_net_apply_async(&mqtt,a,&out,&error) && !commit_count);
            assert(error && !strcmp(error,"forbidden"));
            for (int pass=0;pass<2;pass++) {
                error=NULL;
                out=NULL;
                bool ok=app_cmd_net_apply_async(&ble,a,&out,&error);
                assert(ok == (which!=11) && commit_count==1);
                if (ok) assert(cJSON_IsTrue(GET(out,"saved")) && cJSON_IsTrue(GET(out,"applied")));
                else assert(error && !strcmp(error,pass ? "operation_state" : "storage_failed"));
                cJSON_Delete(out);
            }
        }
        cJSON_Delete(a);
        return;
    }
    const char *method = which == 2 ? "network.tryconnect" : TRY;
    unsigned count = reads;
    cJSON *r = call(ble,method,request,NULL);
    assert(!strcmp(GET(r,"state")->valuestring,"accepted"));
    assert(reads == count + (which != 2) && app_cmd_cfg_txn_active());
    assert(!strcmp(s_config.sta_ssid,"A"));
    cJSON *again = call(ble,method,request,NULL);
    const char *id = GET(r,"operation_id")->valuestring;
    assert(!strcmp(id,GET(again,"operation_id")->valuestring));
    call(ble,TRY,"{\"ssid\":\"B\",\"idempotency_key\":\"k\",\"password\":\"\"}","invalid_argument");
    call(ble,TRY,"{\"ssid\":\"B\",\"idempotency_key\":\"other\"}","busy");
    assert(reads == count + (which != 2));
    app_operation_t *op = app_operation_find(id);
    app_operation_status_t st;
    assert(app_operation_get_status(op,&st));
    char ssid[33],pw[65];
    app_cmd_source_t owner;
    assert(app_cmd_net_job_worker_snapshot(op,st.generation,ssid,sizeof(ssid),pw,sizeof(pw),&owner,NULL));
    assert(owner == APP_CMD_SOURCE_BLE && !strcmp(ssid,profile.ssid));
    assert(!strcmp(pw,which == 0 ? "private-test" : ""));
    job_test_set_ble_connected(false);
    assert(app_cmd_net_trial_store(ssid,pw,owner,id,NULL,op,NULL) == APP_CMD_NET_TRIAL_REJECTED);
    job_test_set_ble_connected(true);
    assert(app_cmd_net_trial_store(ssid,pw,owner,id,NULL,op,NULL) == APP_CMD_NET_TRIAL_STORED);
    bool saved_open = false;
    app_cmd_net_job_lock();
    assert(app_cmd_net_trial_credentials_locked(ssid,sizeof(ssid),pw,sizeof(pw),&saved_open));
    app_cmd_net_job_unlock();
    assert(saved_open == (which == 1));
    cJSON_Delete(again);
    cJSON_Delete(r);
}
int main(void)
{
    for (int i=0; i<13; ++i) {
        pid_t pid = fork();
        assert(pid >= 0);
        if (!pid) { check(i); _exit(0); }
        int status;
        assert(waitpid(pid,&status,0)==pid && WIFEXITED(status) && WEXITSTATUS(status)==0);
    }
    puts("PASS WIFI-02 BLE saved and typed trials, legacy strict gate, timeout, conflict, rejected session, one commit");
    puts("PASS profile tryconnect BLE, exact match, NVS, job, dedup, pin, open, disconnect and legacy");
}
