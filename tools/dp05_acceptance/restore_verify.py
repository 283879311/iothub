import asyncio, sys, json, time, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from r2lib import *
EV=Evidence(evidence_path('phase_g_restore_r2.jsonl'), reset=True)

async def connect_retry(timeout=20):
    deadline=time.time()+timeout; last=None
    while time.time()<deadline:
        try:
            c=await BleClient.connect(timeout=4, address=env_addr())
            await c.login(); return c
        except Exception as e:
            last=e; await asyncio.sleep(0.4)
    raise RuntimeError(f'connect failed: {last}')

async def reconnect_after_reboot(old, timeout=25):
    try: await old.close()
    except Exception: pass
    await asyncio.sleep(1.5)
    return await connect_retry(timeout)

async def main():
    c=await connect_retry()
    info0=await c.v1('device.info',{})
    cfg0=await c.v1('config.get',{'domains':['mqtt','uart','datapipe','network','bluetooth']},timeout=20)
    mq0=(cfg0.get('data') or {}).get('mqtt') or {}
    # restore UART first if needed
    uc=cfg0['data']['uart']
    restore_uart=None
    if not (uc.get('uart_baudrate')==115200 and uc.get('uart_data_bits')==8 and uc.get('uart_stop_bits')==1 and uc.get('uart_parity_mode')=='none'):
        restore_uart=await c.v1('config.set',{'patch':{'uart_baudrate':115200,'uart_data_bits':8,'uart_stop_bits':1,'uart_parity_mode':'none'}},timeout=15)
        c=await reconnect_after_reboot(c,30)
    # disable loopback
    dp=(await c.v1('config.get',{'domains':['datapipe']},timeout=15))['data']['datapipe']
    loop_resp=None
    if dp.get('loopback'):
        loop_resp=await c.v1('data.loopback',{'enabled':False},timeout=15)
    # restore routes
    dp=(await c.v1('config.get',{'domains':['datapipe']},timeout=15))['data']['datapipe']
    routes_resp=None
    if dp.get('saved')!={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}:
        routes_resp=await c.v1('config.set',{'patch':{'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}},timeout=15)
    # restore MQTT original config & token
    patch_mqtt={'mqtt_backend':'tb_selfhost','mqtt_host':env('IOTHUB_TB_HOST'),'mqtt_port':int(env('IOTHUB_TB_PORT')),'mqtt_use_tls':False,'mqtt_token':env('IOTHUB_TB_TOKEN')}
    mqtt_resp=await c.v1('config.set',{'patch':patch_mqtt},timeout=20)
    # wait mqtt connected
    deadline=time.time()+20; mq_ok=False
    while time.time()<deadline:
        st=await c.v1('device.status',{},timeout=10)
        m=(st.get('data',{}).get('mqtt') or {})
        if m.get('connected'): mq_ok=True; break
        await asyncio.sleep(0.4)
    # wait a bit for telemetry/heartbeat
    await asyncio.sleep(1.0)
    info=await c.v1('device.info',{})
    st=await c.v1('device.status',{},timeout=15)
    cfg=await c.v1('config.get',{'domains':['mqtt','uart','datapipe','network','bluetooth']},timeout=20)
    rt=await get_uart_runtime(c)
    mq=cfg['data']['mqtt']; ucfg=cfg['data']['uart']; net=cfg['data']['network']; dp=cfg['data']['datapipe']
    mqtt_ok=all(mq.get(k)==v for k,v in {'mqtt_backend':'tb_selfhost','mqtt_host':env('IOTHUB_TB_HOST'),'mqtt_port':int(env('IOTHUB_TB_PORT')),'mqtt_use_tls':False,'mqtt_token_set':True}.items()) and mq.get('connected') is True
    uart_ok=(ucfg=={'uart_baudrate':115200,'uart_data_bits':8,'uart_stop_bits':1,'uart_parity_mode':'none','uart_rx_gpio':18,'uart_tx_gpio':17})
    match,reason=uart_matches_saved_active(ucfg,rt.get('active'),115200,8,'none',1,'8N1')
    rt_ok=bool(rt.get('runtime_available') and rt.get('driver_installed') and match and rt.get('last_apply_error')=='')
    routes_ok=(dp['saved']=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp['effective']==dp['saved'] and dp['loopback'] is False and dp['mqtt_exclusive'] is False)
    # Static LAN values are intentionally not hard-coded; compare against recorded pre-run snapshot manually.
    net_ok=(net.get('net_mode')=='sta' and net.get('sta_use_static') is False and net.get('sta_password_set') is True)
    # cleanup TB test shared attrs
    uuid=env('IOTHUB_TB_DEVICE_UUID'); base=f'/api/plugins/telemetry/DEVICE/{uuid}'
    st_del1,_=tb_request('DELETE', base+'/SHARED_SCOPE?keys=data')
    st_del2,_=tb_request('DELETE', base+'/SHARED_SCOPE?keys=dp05_probe')
    st_ga,attrs=tb_request('GET', base+'/values/attributes/SHARED_SCOPE')
    # verify telemetry latest update available
    st_ts,tsdata=tb_request('GET', base+'/values/timeseries')
    keys=list(tsdata.keys()) if isinstance(tsdata,dict) else []
    latest_ts=0
    if isinstance(tsdata,dict):
        for k,vals in tsdata.items():
            if isinstance(vals,list) and vals:
                latest_ts=max(latest_ts,max(int(v.get('ts',0)) for v in vals))
    rec={'event':'final_verify_r2','device_info':mask(info),'restore_uart_set':mask(restore_uart) if restore_uart else None,
         'loopback_resp':mask(loop_resp) if loop_resp else None,'routes_resp':mask(routes_resp) if routes_resp else None,
         'mqtt_restore_resp':mask(mqtt_resp),'mqtt_reconnected':mq_ok,
         'mqtt_config':{'mqtt_backend':mq.get('mqtt_backend'),'mqtt_host':'<match>' if mq.get('mqtt_host')==env('IOTHUB_TB_HOST') else '<redacted>','mqtt_port':mq.get('mqtt_port'),'mqtt_use_tls':mq.get('mqtt_use_tls'),'mqtt_token_set':mq.get('mqtt_token_set'),'connected':mq.get('connected'),'last_error':mq.get('last_error')},
         'mqtt_ok':mqtt_ok,'uart_config':ucfg,'uart_ok':uart_ok,'uart_runtime':{k:rt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},'rt_ok':rt_ok,
         'datapipe':dp,'routes_ok':routes_ok,'network_config_selected_ok':net_ok,
         'network_selected':{k:net.get(k) for k in ('net_mode','sta_use_static','sta_password_set','sta_connected','sta_has_ip')},
         'device_mqtt':st.get('data',{}).get('mqtt'),
         'device_network':{k:st.get('data',{}).get('network',{}).get(k) for k in ('sta_connected','sta_has_ip','cfg_state','mqtt_connected')},
         'partition':st.get('data',{}).get('partition'),'uptime_ms':st.get('data',{}).get('uptime_ms'),'reset_reason':st.get('data',{}).get('reset_reason'),'heap':st.get('data',{}).get('heap'),
         'tb_cleanup':{'delete_data_status':st_del1,'delete_probe_status':st_del2,'shared_after':attrs},
         'tb_latest_ts_ms':latest_ts,'tb_timeseries_keys':keys[:20],
         'overall_restore_ok':bool(mqtt_ok and uart_ok and rt_ok and routes_ok and net_ok)}
    EV.add(**rec)
    # second verify after 2s to confirm stable
    await asyncio.sleep(2.0)
    st2=await c.v1('device.status',{},timeout=15)
    cfg2=await c.v1('config.get',{'domains':['mqtt','uart','datapipe']},timeout=15)
    EV.add(event='final_verify_2',mqtt=(cfg2['data'].get('mqtt') or {}),uart=cfg2['data'].get('uart'),datapipe=cfg2['data'].get('datapipe'),
           mqtt_connected=(st2.get('data',{}).get('mqtt') or {}).get('connected'),uptime_ms=st2.get('data',{}).get('uptime_ms'))
    print(json.dumps({k:rec[k] for k in ('mqtt_ok','uart_ok','rt_ok','routes_ok','network_config_selected_ok','overall_restore_ok','mqtt_reconnected','datapipe','tb_cleanup','tb_timeseries_keys')},ensure_ascii=False,indent=1))
    await c.close()
asyncio.run(main())
