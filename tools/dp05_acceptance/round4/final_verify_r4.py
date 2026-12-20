import asyncio,sys,json,time,urllib.request
sys.path.insert(0,'/tmp/dp06a-r4')
from r3lib import *
OUT='/tmp/dp06a-r4/evidence/final_state_r4.jsonl'
def mask_net(o):
    if isinstance(o,dict):
        out={}
        for k,v in o.items():
            lk=str(k).lower()
            if lk in ('sta_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','mqtt_host','sta_password'):
                out[k]='<redacted>'
            else: out[k]=mask_net(v)
        return out
    if isinstance(o,list): return [mask_net(x) for x in o]
    return o
async def main():
    ev=Evidence(OUT,reset=True)
    pre=json.loads(open('/tmp/dp06a-r4/evidence/A_pre.jsonl').read().strip())
    c=await open_session()
    info=await c.v1('device.info',{},timeout=10)
    st=await c.v1('device.status',{},timeout=10)
    cfg=await c.v1('config.get',{'domains':['mqtt','uart','datapipe','network']},timeout=20)
    rt=await get_uart_runtime(c)
    d=cfg.get('data',{}); net=d.get('network',{}); mq=d.get('mqtt',{}); ua=d.get('uart',{}); dp=d.get('datapipe',{})
    pnet=pre['config']['data']['network']
    net_keys=['net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','sta_password_set']
    net_match=all(net.get(k)==pnet.get(k) for k in net_keys)
    routes_ok=(dp.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp.get('effective')==dp.get('saved') and dp.get('loopback') is False)
    uart_ok=(ua.get('uart_baudrate')==115200 and ua.get('uart_data_bits')==8 and ua.get('uart_stop_bits')==1 and ua.get('uart_parity_mode')=='none' and ua.get('uart_rx_gpio')==18 and ua.get('uart_tx_gpio')==17)
    match,reason=uart_matches_saved_active(ua,rt.get('active'),115200,8,'none',1,'8N1')
    mqtt_ok=(mq.get('mqtt_backend')=='tb_selfhost' and mq.get('mqtt_port')==21883 and mq.get('mqtt_use_tls') is False and mq.get('mqtt_token_set') is True and mq.get('connected') is True)
    info_ok=bool(info.get('ok') and (info.get('data') or {}).get('build_sha')=='a86e6ce8f' and (info.get('data') or {}).get('device_id')=='IotHub-C8E4')
    # TB latest telemetry
    tb_age=None; tb_status=None
    try:
        req=urllib.request.Request(env('IOTHUB_TB_BASE')+f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/values/timeseries",
            headers={'X-Authorization':'ApiKey '+env('IOTHUB_TB_API_KEY'),'Accept':'application/json'})
        with urllib.request.urlopen(req,timeout=8) as r:
            tb_status=r.status; data=json.load(r)
        ts=max(int(v.get('ts',0)) for vals in data.values() if isinstance(vals,list) for v in vals if isinstance(v,dict))
        tb_age=round((time.time()*1000-ts)/1000,1)
    except Exception as e:
        tb_status=None; tb_age=None
    rec={'event':'final_state_r4','device_info':mask(info),'info_ok':info_ok,
         'uptime_ms':(st.get('data') or {}).get('uptime_ms'),'reset_reason':(st.get('data') or {}).get('reset_reason'),
         'partition':(st.get('data') or {}).get('partition'),'device_mqtt':(st.get('data') or {}).get('mqtt'),
         'device_network':{k:(st.get('data',{}).get('network') or {}).get(k) for k in ('sta_connected','sta_has_ip','cfg_state','mqtt_connected')},
         'mqtt_config':mask_net(mq),'mqtt_ok':mqtt_ok,'uart_config':ua,'uart_ok':uart_ok,
         'uart_runtime':{k:rt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},
         'uart_runtime_match':bool(match),'uart_runtime_reason':reason,
         'datapipe':dp,'routes_ok':routes_ok,'network_selected_match_pre':bool(net_match),
         'network_selected':{k:net.get(k) for k in net_keys if k not in ('sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2')},
         'tb_latest_age_s':tb_age,'tb_http_status':tb_status,
         'overall_ok':bool(info_ok and mqtt_ok and uart_ok and match and routes_ok and net_match)}
    ev.add(**rec)
    print(json.dumps(rec,ensure_ascii=False,indent=1))
    await c.close()
asyncio.run(main())
