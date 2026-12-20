import asyncio, json, os, sys, time, urllib.request
from pathlib import Path
sys.path.insert(0, '/tmp/dp07-r6/tools/dp05_acceptance')
from r2lib import *
EV=Evidence('/tmp/dp07-r6/evidence/A11_final_state.jsonl', reset=True)
EXPECT_SHA='7c370682c'; EXPECT_DEV='IotHub-C8E4'
BASE=json.loads(Path('/tmp/dp07-r6/state/baseline.json').read_text())
def mask_net(o):
    if isinstance(o,dict):
        out={}
        for k,v in o.items():
            lk=str(k).lower()
            if lk in ('sta_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','mqtt_host','sta_password','bssid','connected_ssid','client_id','mac'):
                out[k]='<redacted>' if isinstance(v,str) and v else v
            elif any(x in lk for x in ('token','password','passwd','secret')) and isinstance(v,(str,int)) and not isinstance(v,bool) and v:
                out[k]='<redacted>'
            else: out[k]=mask_net(v)
        return out
    if isinstance(o,list): return [mask_net(x) for x in o]
    return o
async def main():
    c=await open_session()
    info=await c.v1('device.info',{},timeout=10)
    st=await c.v1('device.status',{},timeout=15)
    cfg=await c.v1('config.get',{'domains':['mqtt','uart','datapipe','network']},timeout=20)
    rt=await get_uart_runtime(c)
    d=cfg.get('data',{}); mq=d.get('mqtt') or {}; ua=d.get('uart') or {}; dp=d.get('datapipe') or {}; net=d.get('network') or {}
    b=BASE['config']; b_net=b.get('network') or {}; b_mq=b.get('mqtt') or {}; b_ua=b.get('uart') or {}
    net_keys=['net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2']
    net_match=all(net.get(k)==b_net.get(k) for k in net_keys)
    mq_match=all(mq.get(k)==b_mq.get(k) for k in ('mqtt_backend','mqtt_host','mqtt_port','mqtt_use_tls','mqtt_token_set'))
    uart_match=(ua==b_ua)
    frame_ok,frame_reason=uart_matches_saved_active(ua,rt.get('active'),115200,8,'none',1,'8N1')
    rt_ok=bool(rt.get('runtime_available') and rt.get('driver_installed') and frame_ok and rt.get('last_apply_error')=='')
    routes_ok=bool(dp.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp.get('effective')==dp.get('saved') and dp.get('loopback') is False and dp.get('mqtt_exclusive') is False)
    id_ok=bool(info.get('ok') and (info.get('data') or {}).get('build_sha')==EXPECT_SHA and (info.get('data') or {}).get('device_id')==EXPECT_DEV and (info.get('data') or {}).get('firmware')=='1.3-ae607a1f-dirty')
    mqtt_ok=bool((st.get('data') or {}).get('mqtt',{}).get('connected') is True and mq.get('mqtt_backend')=='tb_selfhost' and mq.get('mqtt_port')==21883 and mq.get('mqtt_use_tls') is False and mq.get('mqtt_token_set') is True)
    uuid=env('IOTHUB_TB_DEVICE_UUID',required=True)
    std,dev=tb_request('GET', f'/api/device/{uuid}')
    stg,attrs=tb_request('GET', f'/api/plugins/telemetry/DEVICE/{uuid}/values/attributes/SHARED_SCOPE')
    shared_empty=bool(stg==200 and attrs==[])
    # TB latest telemetry age (no values logged)
    tb_age=None; tb_status=None
    try:
        req=urllib.request.Request(tb_base()+f'/api/plugins/telemetry/DEVICE/{uuid}/values/timeseries',headers={'X-Authorization':'ApiKey '+env('IOTHUB_TB_API_KEY',required=True),'Accept':'application/json'})
        with urllib.request.urlopen(req,timeout=8) as r:
            tb_status=r.status; data=json.load(r)
        ts=max(int(v.get('ts',0)) for vals in data.values() if isinstance(vals,list) for v in vals if isinstance(v,dict))
        tb_age=round((time.time()*1000-ts)/1000,1)
    except Exception: pass
    rec={'event':'final_state','device_info':mask(info),'id_ok':id_ok,
         'uptime_ms':(st.get('data') or {}).get('uptime_ms'),'reset_reason':(st.get('data') or {}).get('reset_reason'),'partition':(st.get('data') or {}).get('partition'),
         'mqtt':mask_net(mq),'mqtt_ok':mqtt_ok,'uart':ua,'uart_ok':uart_match,'uart_runtime_ok':rt_ok,'uart_frame_reason':frame_reason,
         'datapipe':dp,'routes_ok':routes_ok,'network_selected_match_pre':net_match,
         'network_selected':{k:net.get(k) for k in ('net_mode','sta_use_static')},
         'tb_device_http':std,'tb_device_name':(dev or {}).get('name') if isinstance(dev,dict) else None,
         'tb_shared_http':stg,'shared_attrs_empty':shared_empty,'tb_latest_age_s':tb_age,'tb_http_status':tb_status,
         'overall_ok':bool(id_ok and mqtt_ok and uart_match and rt_ok and routes_ok and net_match and mq_match and shared_empty and tb_age is not None and tb_age<120)}
    EV.add(**rec)
    print(json.dumps({'id_ok':id_ok,'mqtt_ok':mqtt_ok,'uart_ok':uart_match,'runtime_ok':rt_ok,'routes_ok':routes_ok,'net_match':net_match,'mq_match':mq_match,'shared_empty':shared_empty,'tb_age':tb_age,'overall_ok':rec['overall_ok']},ensure_ascii=False))
    await c.close()
asyncio.run(main())
