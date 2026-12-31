#pragma once

static void test_journal_faults(const uint8_t *image, size_t size, const char *ver)
{
    unsigned count = selects;
    for (int i=0; i<3; ++i) {
        deliver(image,size,ver);
        journal_write_fail = i==0;
        journal_commit_fail = i==1;
        journal_read_fail = i==2;
        dl_response(image,size,ver);
        assert(strstr(rx_report,"intent_write_failed") && strstr(fw_body,"FAILED"));
        assert(selects==count && boot==running && !opened);
        journal_write_fail = journal_commit_fail = journal_read_fail = false;
        journal_len = 0; /* independent fault cases */
    }
    puts("PASS OTA-04 NVS write, commit and readback errors prevent selection");
}

/* Run before the first successful selection. The receiver is still able to
 * download, so unchanged request count proves real suppression. */
static void test_suppression(const uint8_t *image, size_t size, const char *ver)
{
    assert(journal_len);
    ota_tx_boot();
    unsigned requests = chunk_requests;
    dl_snapshot(image,size,ver);
    ota_on_published(s_mqtt.client,77);
    assert(chunk_requests==requests && strstr(fw_body,"FAILED"));
    int failed = fw_mid;
    ota_on_published(s_mqtt.client,failed);
    ota_tx_boot();
    dl_snapshot(image,size,ver);
    ota_on_published(s_mqtt.client,88);
    assert(failed==fw_mid && chunk_requests==requests);
    char topic[64];
    app_mqtt_request_ota(s_mqtt.client);
    snprintf(topic,sizeof(topic),APP_MQTT_BINDING_RESPONSE "%u",(unsigned)s_ota_request);
    const char invalid[]="{\"shared\":{\"fw_size\":5}}";
    publish(topic,invalid,sizeof(invalid)-1);
    assert(journal_len);
    dl_snapshot(image,size,ver);
    assert(chunk_requests==requests);
    dl_snapshot(image,size-1,ver);
    assert(chunk_requests==requests+1 && !journal_len);
    app_mqtt_request_ota(s_mqtt.client);
    snprintf(topic,sizeof(topic),APP_MQTT_BINDING_RESPONSE "%u",(unsigned)s_ota_request);
    publish(topic,"{}",2);
    puts("PASS OTA-04 unchanged failure held across boots, malformed ignored, replacement allowed");
}

static void test_boot_result(const uint8_t *image, size_t size, const char *ver)
{
    assert(download_mid < downloaded_mid && downloaded_mid < verified_mid);
    assert(strstr(fw_body,"UPDATING") && !strstr(fw_body,"UPDATED") && journal_len);
    uint8_t copy[sizeof(journal)];
    size_t saved = journal_len;
    memcpy(copy,journal,saved);
    esp_app_desc_t old = simulated_running;
    running=boot;
    fault=PENDING;
    memcpy(&simulated_running,image+32,sizeof(simulated_running));
    assert(!strcmp(simulated_running.version,ver));
    ota_tx_boot();
    assert(ota_tx_trial() && ota_tx_poll(15000)==OTA_TX_WAIT);
    dl_snapshot(image,size,ver);
    assert(ota_tx_poll(16000)==OTA_TX_WAIT); /* services incomplete */
    ota_tx_services_ready(true);
    ota_dl_disconnect();
    assert(ota_tx_poll(17000)==OTA_TX_WAIT && !confirm_calls);
    dl_subscribe();
    dl_snapshot(image,size,ver);
    assert(ota_tx_poll(14999)==OTA_TX_WAIT && !confirm_calls);
    fail_confirm=true;
    assert(ota_tx_poll(18000)==OTA_TX_WAIT && confirm_calls==1);
    assert(!ota_tx_report(18000));
    fail_confirm=false;
    assert(ota_tx_poll(19000)==OTA_TX_VALID && confirm_calls==2);
    assert(!ota_tx_trial() && journal_len);
    /* Restart between mark-valid and delivery. */
    ota_tx_boot();
    assert(!ota_tx_report(20000));
    dl_snapshot(image,size,ver);
    /* The next live notification might be for a replacement. Deliberately
     * lose its snapshot response. Never report the old result on timeout. */
    int previous = fw_mid;
    app_mqtt_request_ota(s_mqtt.client);
    for (int i=0; i<21; ++i) ota_tick();
    assert(!ota_tx_report(60000) && journal_len);
    unsigned queries = ota_queries;
    ota_on_published(s_mqtt.client,87);
    assert(ota_queries==queries+1 && fw_mid==previous);
    dl_response(image,size,ver);
    puts("PASS OTA-04 metadata refresh timeout suppresses stale terminal status");
    fw_deny=true;
    int before = fw_mid;
    ota_on_published(s_mqtt.client,88);
    assert(before==fw_mid && journal_len);
    fw_deny=false;
    ota_on_published(s_mqtt.client,89);
    assert(strstr(fw_body,"UPDATED") && strstr(fw_body,ver) && fw_mid==before+1);
    ota_on_published(s_mqtt.client,90);
    assert(journal_len && fw_mid==before+1);
    ota_dl_disconnect();
    ota_tx_published(fw_mid);
    assert(journal_len);
    dl_subscribe();
    dl_snapshot(image,size,ver);
    ota_on_published(s_mqtt.client,91);
    assert(fw_mid==before+2 && journal_len);
    ota_on_published(s_mqtt.client,fw_mid);
    assert(!journal_len);
    puts("PASS OTA-04 service gate, fresh session, confirmation retry, VALID restart and terminal PUBACK");

    memcpy(journal,copy,saved);
    journal_len=saved;
    fault=PENDING;
    simulated_running.app_elf_sha256[0]^=1;
    ota_tx_boot();
    ota_tx_services_ready(true);
    dl_snapshot(image,size,ver);
    assert(ota_tx_poll(119999)==OTA_TX_WAIT && confirm_calls==2);
    assert(ota_tx_poll(120000)==OTA_TX_ROLLBACK_RETURNED && rollback_calls==1);
    assert(!ota_tx_report(120001));
    simulated_running.app_elf_sha256[0]^=1;
    ota_tx_boot();
    ota_tx_services_ready(true);
    assert(ota_tx_poll(119999)==OTA_TX_WAIT);
    assert(ota_tx_poll(120000)==OTA_TX_ROLLBACK_RETURNED && rollback_calls==2);
    /* Simulate an actual rollback by booting the old slot with intent intact. */
    simulated_running=old;
    running=boot=1-running;
    fault=OKAY;
    ota_tx_boot();
    dl_snapshot(image,size,ver);
    ota_on_published(s_mqtt.client,92);
    assert(strstr(fw_body,"FAILED") && strstr(fw_body,"boot_not_confirmed"));
    ota_on_published(s_mqtt.client,fw_mid);
    assert(journal_len);
    ota_tx_boot();
    app_ota_tb_target_t empty={0};
    assert(!ota_tx_observe(OTA_TB_UNASSIGNED,&empty));
    ota_tx_cleanup();
    assert(!journal_len);
    puts("PASS OTA-04 wrong ELF, platform timeout, rollback FAILED and confirmed unassignment");
}
