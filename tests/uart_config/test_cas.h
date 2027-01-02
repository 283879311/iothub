#pragma once
/* Synthetic values only. Pass v1 args through the real config.set handler. */
static cJSON *cas_args(const char *patch, const char *instance, double expected)
{
    cJSON *args = cJSON_CreateObject();
    assert(cJSON_AddItemToObject(args, "patch", cJSON_Parse(patch)));
    if (instance) cJSON_AddStringToObject(args, "if_instance", instance);
    if (expected) cJSON_AddNumberToObject(cJSON_AddObjectToObject(args, "if_revision"), "mqtt", expected);
    return args;
}

static void cas_write(cJSON *args, const char *error, uint32_t revision)
{
    app_cmd_context_t ctx = app_cmd_ctx_entry(APP_CMD_SOURCE_BLE);
    ctx.auth_level = APP_CMD_AUTH_LOCAL_TOKEN;
    cJSON *data = NULL;
    const char *msg = NULL;
    app_cmd_result_t out;
    unsigned before = saves, restarts = mqtt_restarts;
    bool ok = app_cmd_v1_execute(&ctx, "config.set", args, &data, &out, &msg);
    cJSON_Delete(args);
    assert(ok == !error && !out.reboot_after_response);
    if (ok) {
        assert(!msg && !out.conflict_revision && cJSON_IsTrue(GET(data,"saved")));
        assert(cJSON_GetNumberValue(GET(GET(data,"revision"),"mqtt")) == revision);
        assert(strlen(cJSON_GetStringValue(GET(data,"config_instance"))) == 16);
        assert(saves == before + out.changed_any && mqtt_restarts == restarts + out.changed_any);
    } else {
        assert(!data && msg && !strcmp(msg, error) && !out.changed_any);
        assert(saves == before && mqtt_restarts == restarts);
        assert(out.conflict_revision == revision);
        data = cJSON_CreateObject();
        cJSON_AddBoolToObject(data,"ok",false);
        cJSON_AddStringToObject(data,"error",msg);
        app_ble_cmd_wrap_v1(&data, NULL, out.conflict_revision);
        cJSON *e = GET(data,"error");
        if (revision) {
            assert(!strcmp(cJSON_GetStringValue(GET(e,"code")),"config_conflict"));
            assert(!strcmp(cJSON_GetStringValue(GET(e,"domain")),"mqtt"));
            assert(cJSON_GetNumberValue(GET(e,"current_revision")) == revision);
        } else assert(!GET(e,"current_revision"));
    }
    char *wire = cJSON_PrintUnformatted(data);
    assert(wire && !strstr(wire,"synthetic-"));
    cJSON_free(wire);
    cJSON_Delete(data);
    assert(!memcmp(&stored, &s_config, sizeof(stored)));
}

typedef struct { cJSON *args; cfg_write_result_t result; esp_err_t err; } cas_writer_t;
static void *cas_thread(void *arg)
{
    cas_writer_t *w = arg;
    pthread_barrier_wait(&start);
    w->err = config_apply_request(w->args, NULL, NULL, &w->result);
    return NULL;
}

static void test_mqtt_cas(void)
{
    s_reboot_pending = false;
    s_config.magic = APP_CONFIG_MAGIC;
    s_config.version = APP_CONFIG_VERSION;
    memset(s_config.reserved_ap_password, 0, sizeof(s_config.reserved_ap_password));
    stored = s_config;
    assert(app_config_scrub_legacy_ap(&s_config));
    assert(app_config_save(&s_config) == ESP_OK);
    assert(!app_config_scrub_legacy_ap(&s_config));
    app_revision_t first = app_revision_read(&s_config);
    assert(first.mqtt == 1);
    char id[17];
    app_revision_format(&first, id);
    const char *p = "{\"mqtt_token\":\"synthetic-one\"}";
    cas_write(cas_args(p, id, 1), NULL, 2);
    cJSON *root = read_mqtt(stored);
    cJSON *mqtt = GET(root,"mqtt");
    assert(!strcmp(cJSON_GetStringValue(GET(root,"config_instance")),id));
    assert(cJSON_GetNumberValue(GET(mqtt,"revision")) == 2);
    assert(cJSON_IsTrue(GET(mqtt,"mqtt_token_set")) && !GET(mqtt,"mqtt_token"));
    cJSON_Delete(root);
    unsigned base = saves;
    cas_write(cas_args(p, id, 2), NULL, 2);
    cas_write(cas_args("{\"mqtt_token\":\"\"}", id, 2), NULL, 2);
    cas_write(cas_args(p, id, 1), "revision_mismatch", 2);
    cas_write(cas_args(p, NULL, 2), "invalid_config", 0);
    cas_write(cas_args(p, id, 0), "invalid_config", 0);
    cas_write(cas_args(p, id, 2.5), "invalid_config", 0);
    cas_write(cas_args(p, id, 4294967296.), "invalid_config", 0);
    cas_write(cas_args("{\"mqtt_port\":1883,\"token\":\"x\",\"mqtt_token\":\"y\"}",id,2),
              "invalid_config",0);
    cas_write(cas_args("{\"mqtt_port\":1883,\"uart_baudrate\":9600}",id,2),
              "domain_not_supported",0);
    rpc(p,true,"forbidden",false);
    assert(saves == base);
    cas_write(cas_args("{\"token\":\"synthetic-two\"}",NULL,0), NULL, 3);
    cas_write(cas_args(p,id,2), "revision_mismatch",3);
    assert(!strcmp(stored.mqtt_token,"synthetic-two"));
    commit_error = true;
    cas_write(cas_args(p,id,3), "save_failed",0);
    commit_error = false;
    read_error = true;
    cas_write(cas_args(p,id,3), "save_failed",0);
    read_error = false;
    cas_write(cas_args("{\"token_clear\":true}",id,3), NULL,4);
    assert(!stored.mqtt_token[0]);
    cas_write(cas_args("{\"mqtt_host\":\"host.example\",\"mqtt_port\":2883,\"mqtt_use_tls\":true}",id,4), NULL,5);
    cJSON *patch = cJSON_Parse("{\"uart_baudrate\":57600}");
    assert(config_apply_patch(patch,NULL,NULL) == ESP_OK);
    cJSON_Delete(patch);
    unsigned old_saves = saves;
    read_error = true;
    assert(!app_config_load(&s_config) && saves == old_saves);
    read_error = false;
    assert(app_config_load(&s_config) && !app_config_scrub_legacy_ap(&s_config));
    assert(!memcmp(&stored,&s_config,sizeof(stored)) && saves == old_saves);
    assert(app_revision_read(&s_config).mqtt == 5);
    puts("PASS M1-12 BLE read/write, legacy token-only, stale, clear, no-op, RPC guard and NVS errors");

    assert(!pthread_barrier_init(&start, NULL, 2));
    for (unsigned i = 5; i < 105; i++) {
        pthread_t threads[2];
        cas_writer_t w[2] = {0};
        unsigned n = saves;
        for (unsigned j = 0; j < 2; j++) {
            char body[80];
            snprintf(body,sizeof(body),"{\"mqtt_token\":\"synthetic-%u-%u\"}",i,j);
            w[j].args = cas_args(body,id,i);
            assert(!pthread_create(&threads[j],NULL,cas_thread,&w[j]));
        }
        for (unsigned j = 0; j < 2; j++) {
            assert(!pthread_join(threads[j],NULL));
            assert(w[j].result.mqtt == i+1);
            cJSON_Delete(w[j].args);
        }
        assert((w[0].err == ESP_OK) != (w[1].err == ESP_OK));
        assert(!strcmp(w[w[0].err == ESP_OK].result.mismatch,"revision_mismatch"));
        assert(saves == n+1 && !memcmp(&stored,&s_config,sizeof(stored)));
    }
    assert(!pthread_barrier_destroy(&start));
    puts("PASS M1-12 100 simultaneous CAS pairs, one commit per pair");

    first.mqtt = UINT32_MAX;
    app_revision_store(&s_config,&first);
    stored = s_config;
    cas_write(cas_args(p,id,UINT32_MAX),NULL,1);
    cas_write(cas_args(p,id,1),"instance_mismatch",1);
    for (int reset = 0; reset < 2; reset++) {
        app_revision_t old = app_revision_read(&stored);
        app_revision_format(&old,id);
        if (!reset) {
            /* 1.3.7 clears both AP strings, preserving the rest of v11. */
            memset(stored.reserved_ap_password,0,sizeof(stored.reserved_ap_password));
            assert(app_config_load(&s_config) && app_config_scrub_legacy_ap(&s_config));
            assert(!strcmp(s_config.mqtt_token,"synthetic-one"));
        } else {
            app_config_set_defaults(&s_config);
            assert(!s_config.mqtt_token[0] && s_config.version == APP_CONFIG_VERSION);
        }
        assert(app_config_save(&s_config) == ESP_OK);
        assert(app_config_load(&s_config) && !app_config_scrub_legacy_ap(&s_config));
        cas_write(cas_args(p,id,1),"instance_mismatch",1);
    }
    puts("PASS M1-12 rollover, legacy scrub / upgrade and reset invalidate old instances");
}
