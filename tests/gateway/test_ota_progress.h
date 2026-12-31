#pragma once

static unsigned metric(const char *key)
{
    cJSON *root=cJSON_Parse(rx_report);
    assert(root && !GET(root,"fw_state"));
    const cJSON *v=GET(root,key);
    assert(cJSON_IsNumber(v) && v->valuedouble>=0 && v->valuedouble<=UINT32_MAX);
    unsigned value=(unsigned)v->valuedouble;
    assert(v->valuedouble==value);
    cJSON_Delete(root);
    return value;
}

#if APP_TB_OTA_INSTALL
static void check_progress_download(const uint8_t *data, size_t size, const char *ver)
{
    assert(size >= 20 * OTA_DL_BLOCK);
    unsigned before=rx_samples;
    int states=fw_mid;
    dl_snapshot(data,size,ver);
    unsigned id=request_id;
    assert(rx_samples==before+1 && fw_mid==states+1 && !request_chunk);
    assert(metric("ota_rx_request")==id && !metric("ota_progress"));
    assert(!metric("ota_elapsed_s") && !metric("ota_speed_bps") && !metric("ota_rx_bytes"));
    unsigned last=0, index=0;
    for (size_t pos=0; pos<size; pos+=OTA_DL_BLOCK) {
        size_t n=size-pos > OTA_DL_BLOCK ? OTA_DL_BLOCK : size-pos;
        unsigned pct=(unsigned)((pos+n)*100/size);
        pct=pct>=100 ? 95 : pct/5*5;
        reject_rx_sample=(pct==25 && last!=25);
        dl_reply(id,index++,data+pos,(int)n);
        reject_rx_sample=false;
        assert(request_id==id && request_chunk==index);
        assert(fw_mid==states+1 && rx_samples==before+1+pct/5);
        if (last!=pct) {
            assert(pct==last+5 && metric("ota_progress")==pct);
            assert(metric("ota_rx_bytes")==pos+n && metric("ota_rx_request")==id);
            unsigned elapsed=metric("ota_elapsed_s");
            /* Host clock advances in whole seconds. */
            assert(elapsed && metric("ota_speed_bps")==(uint64_t)(pos+n)*8/elapsed);
            last=pct;
        }
    }
    assert(last==95 && rx_samples==before+20);
    dl_reply(id,index,NULL,0);
    assert(rx_samples==before+21 && metric("ota_progress")==100);
    assert(metric("ota_rx_bytes")==size && fw_mid==states+3);
    assert(metric("ota_speed_bps")==(uint64_t)size*8/metric("ota_elapsed_s"));
    puts("PASS OTA-06 0..100 in 5% steps, committed bytes, bit/s, dropped report and fw_state isolation");
}
#endif
