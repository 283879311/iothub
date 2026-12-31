#pragma once

static void deliver(const uint8_t *image, size_t len, const char *version)
{
    dl_snapshot(image, len, version);
    assert(strstr(rx_report,"receiving") && !request_chunk);
    unsigned id = request_id, i = 0;
    for (size_t pos = 0; pos < len; pos += OTA_DL_BLOCK) {
        size_t left = len-pos;
        int n = left > OTA_DL_BLOCK ? OTA_DL_BLOCK : left;
        dl_reply(id, i, image + pos, n);
        if (request_chunk == i) return; /* rejected or disconnected */
        assert(request_id == id && request_chunk == i+1);
        ++i;
    }
    dl_reply(id, i, NULL, 0);
}

#include "test_ota_transaction.h"

static void test_ota_download(void)
{
    static uint8_t image[0x1e0000];
    const size_t len = 4113;
    const char *ver = "1.3.2";
    tb = true;
    clear_output();
    routes(0,0,3);
    s_ota_ready = true;
    dl_subscribe();
    unsigned initial = reboots;
    bool was_published=published, was_pending=atomic_load(&s_reboot_pending);
    esp_app_desc_t original=simulated_running;
    image[0]=0xe9;
    image[1]=1;
    image[29]=1; /* first segment 256 B */
    esp_app_desc_t desc = {.magic_word=ESP_APP_DESC_MAGIC_WORD,
                           .project_name="iothub",.version="1.3.2"};
    memcpy(image+32, &desc, sizeof(desc));
    for (size_t i=288; i<sizeof(image); ++i) image[i]=(uint8_t)(i*13);

    deliver(image, 287, ver);
    assert(strstr(rx_report,"short_header"));
    const struct {size_t pos; const char *status;} bad[] = {
        {0,"bad_image_header"}, {12,"wrong_chip"}, {32,"bad_app_desc"},
        {48,"wrong_version"}, {80,"wrong_project"}
    };
    for (size_t i=0; i<sizeof(bad)/sizeof(bad[0]); ++i) {
        image[bad[i].pos]^=1;
        deliver(image,len,ver);
        assert(strstr(rx_report,bad[i].status));
        image[bad[i].pos]^=1;
    }
    for (fault=WRONG_SLOT; fault<=PENDING; ++fault) {
        deliver(image,len,ver);
        assert(strstr(rx_report,"slot_unavailable"));
    }
    fault=OKAY;
    boot=1;
    deliver(image,len,ver);
    assert(strstr(rx_report,"slot_unavailable") && !begins && !writes);
    boot=0;
    puts("PASS OTA-03 reject wrong chip, project, version and unsafe slots before erase");

    const struct {int code; const char *status;} failures[] = {
        {BEGIN_FAIL,"begin_failed"}, {WRITE_FAIL,"write_failed"}, {END_FAIL,"end_failed"},
        {BAD_LEN,"image_length"}, {BAD_DESC,"wrong_project"},
        {CORRUPT,"flash_mismatch"}, {READ_FAIL,"flash_mismatch"}
    };
    for (size_t i=0; i<sizeof(failures)/sizeof(failures[0]); ++i) {
        fault=failures[i].code;
        deliver(image,len,ver);
        assert(strstr(rx_report,failures[i].status) && !opened && !boot && !selects);
        assert(metric("ota_progress") < 100);
        if (fault==WRITE_FAIL) assert(!metric("ota_rx_bytes"));
        assert(begins==ends+aborts);
    }
    fault=STOP_IN_WRITE;
    deliver(image,len,ver);
    assert(!opened && !selects && begins==ends+aborts);
    fault=OKAY;
    dl_subscribe();
    dl_snapshot(image,len,ver);
    unsigned old=request_id, n=writes;
    dl_reply(old,0,image,2048);
    dl_reply(old,0,image,2048);
    assert(opened && writes==n+1);
    assert(metric("ota_rx_bytes")==2048 && metric("ota_progress")==45);
    ota_dl_disconnect();
    assert(!opened && begins==ends+aborts);
    dl_subscribe();
    dl_snapshot(image,len,ver);
    dl_reply(old,1,image,2048);
    assert(!opened);
    assert(!metric("ota_rx_bytes") && !metric("ota_progress"));
    dl_reply(request_id,0,image,2048);
    dl_reply(request_id,1,image,2048);
    dl_reply(request_id,2,image+4096,17);
    dl_reply(request_id,3,NULL,0);
    assert(strstr(rx_report,"checksum_mismatch") && !opened && !selects);
    assert(metric("ota_progress")==95);
    puts("PASS OTA-03 write, end, readback, corruption, disconnect and handle cleanup");

    deliver(image,len,ver);
    assert(s_ota_request && strstr(rx_report,"flash_verified") && !boot);
    char topic[64];
    snprintf(topic,sizeof(topic),APP_MQTT_BINDING_RESPONSE "%u",(unsigned)s_ota_request);
    publish(topic,"{}",2);
    assert(strstr(rx_report,"idle") && !selects);
    deliver(image,len,ver);
    dl_response(image,len,"1.3.3");
    assert(!selects && !request_chunk && strstr(rx_report,"receiving"));
    deliver(image,len,ver);
    /* The delayed response carries the ID issued before expiry. */
    uint32_t expired = s_ota_request;
    unsigned before_timeout = ota_queries;
    for (int i=0; i<21; ++i) ota_tick();
    assert(!s_ota_request && ota_queries == before_timeout);
    dl_response_for(expired,image,len,ver);
    assert(strstr(rx_report,"metadata_timeout") && !selects);
    deliver(image,len,ver);
    dl_response(image,len,"1.3.3");
    test_journal_faults(image,len,ver);
    deliver(image,len,ver);
    fault=SELECT_FAIL;
    dl_response(image,len,ver);
    assert(strstr(rx_report,"select_failed") && !boot && selects==1 && reboots==initial);
    puts("PASS OTA-03 no reboot on revoke, replacement, expired snapshot or select failure");

    fault=OKAY;
    test_suppression(image,len,ver);
    running=boot=1;
    size_t size=sizeof(image);
    const char *bin=getenv("OTA_TEST_IMAGE");
    if (bin) {
        FILE *f=fopen(bin,"rb");
        assert(f);
        size=fread(image,1,sizeof(image),f);
        assert(size>288 && fgetc(f)==EOF && !ferror(f));
        fclose(f);
        strcpy(simulated_running.version,"1.2.9");
        ver=getenv("OTA_TEST_VERSION");
        if (!ver) ver="1.3.0";
    }
    check_progress_download(image,size,ver);
    assert(!opened && used==size && !memcmp(image,flash_bytes,size));
    assert(strstr(rx_report,"flash_verified") && boot==1 && selects==1 && s_ota_request);
    snprintf(topic,sizeof(topic),APP_MQTT_BINDING_RESPONSE "%u",(unsigned)s_ota_request);
    published=true;
    atomic_store(&s_reboot_pending,false);
    dl_response(image,size,ver);
    assert(boot==0 && selects==2 && reboots==initial+1 && strstr(rx_report,"boot_selected"));
    assert(metric("ota_progress")==100 && metric("ota_rx_bytes")==size);
    publish(topic,"{}",2);
    dl_snapshot(image,size,ver);
    assert(selects==2 && reboots==initial+1 && begins==aborts+ends);
    drain();
    expect(BLE,NULL,0);
    expect(UART,NULL,0);
    expect(MQTT,NULL,0);
    /* The mock records a planned reset but does not restart the test process. */
    assert(atomic_load(&s_reboot_pending));
    atomic_store(&s_reboot_pending,was_pending);
    published=was_published;
    test_boot_result(image,size,ver);
    simulated_running=original;
    running=boot=0;
    s_ota_ready=false;
    tb=false;
    printf("PASS OTA-03 rechecked %zu bytes, one selection and reboot (mock)\n",size);
}
