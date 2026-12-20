import asyncio, sys, json, time, base64, re, urllib.request
from pathlib import Path
sys.path.insert(0, '/tmp/dp07b-20261220')
from dp07a_lib import *
EV=Evidence('/tmp/dp07b-20261220/evidence/A_final_state.jsonl', reset=True)
EVTB=Evidence('/tmp/dp07b-20261220/evidence/F_tb_regression.jsonl', reset=True)
BASE=json.loads(Path('/tmp/dp07b-20261220/state/baseline.json').read_text())

def tb_twoway(payload,timeout=20):
    uuid=env('IOTHUB_TB_DEVICE_UUID',required=True); t0=time.time()
    st,b=http_json('POST',tb_base()+f'/api/rpc/twoway/{uuid}',body=payload,headers={**tb_headers(),'Content-Type':'application/json'},timeout=timeout)
    return st,b,round((time.time()-t0)*1000,1)
def set_shared_data(p):
    val=base64.b64encode(p).decode()
    return tb_request('POST',f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/attributes/SHARED_SCOPE",body={'data':val})
def delete_shared_data():
    return tb_request('DELETE',f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/SHARED_SCOPE?keys=data")
def get_shared_attrs():
    return tb_request('GET',f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/values/attributes/SHARED_SCOPE")

async def main():
    c=await open_session(); await check_identity(c,EV)
    st0=await c.v1('device.status',{},timeout=15); d0=st0.get('data') or {}; up0=d0.get('uptime_ms'); reset0=d0.get('reset_reason')
    cfg0=await c.v1('config.get',{'domains':['mqtt','uart','datapipe','network']},timeout=20); dc0=cfg0.get('data') or {}
    EV.add(event='pre_final_restore',uptime_ms=up0,reset_reason=reset0,mqtt=mask(dc0.get('mqtt') or {}),uart=dc0.get('uart'),datapipe=dc0.get('datapipe'))
    dp=dc0.get('datapipe') or {}; mq=dc0.get('mqtt') or {}
    if dp.get('saved')!={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}:
        r=await c.v1('config.set',{'patch':{'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}},timeout=20)
        EV.add(event='restore_routes',response=mask(r),ok=bool(r.get('ok')))
        await asyncio.sleep(0.3)
    if not (mq.get('mqtt_backend')=='tb_selfhost' and mq.get('mqtt_port')==21883 and mq.get('mqtt_token_set') is True):
        rt=await restore_tb(c); EV.add(event='restore_tb',**rt)
    await asyncio.sleep(0.5)
    # verify final config
    info=await c.v1('device.info',{},timeout=10)
    st=await c.v1('device.status',{},timeout=15); d=st.get('data') or {}
    cfg=await c.v1('config.get',{'domains':['mqtt','uart','datapipe','network']},timeout=20); dc=cfg.get('data') or {}
    rt=await get_uart_runtime(c)
    mq1=dc.get('mqtt') or {}; ua=dc.get('uart') or {}; dp1=dc.get('datapipe') or {}; net=dc.get('network') or {}
    b=BASE['config']; b_mq=b.get('mqtt') or {}; b_ua=b.get('uart') or {}; b_net=b.get('network') or {}
    mq_match=all(mq1.get(k)==b_mq.get(k) for k in ('mqtt_backend','mqtt_host','mqtt_port','mqtt_use_tls','mqtt_token_set'))
    uart_match=(ua==b_ua)
    net_keys=['net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2']
    net_match=all(net.get(k)==b_net.get(k) for k in net_keys)
    routes_ok=bool(dp1.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp1.get('effective')==dp1.get('saved') and dp1.get('loopback') is False)
    frame,reason=uart_matches_saved_active(ua,rt.get('active'),115200,8,'none',1,'8N1')
    rt_ok=bool(rt.get('runtime_available') and rt.get('driver_installed') and frame and rt.get('last_apply_error')=='')
    id_ok=bool(info.get('ok') and (info.get('data') or {}).get('device_id')==EXPECT_DEV and (info.get('data') or {}).get('build_sha')==EXPECT_SHA and (info.get('data') or {}).get('firmware')==EXPECT_VER)
    stg,attrs=get_shared_attrs(); shared_ok=bool(stg==200 and attrs==[])
    mqtt_conn=((d.get('mqtt') or {}).get('connected') is True)
    up1=d.get('uptime_ms')
    no_reboot=bool(c.cli.is_connected and up0 is not None and up1 is not None and up1>up0 and d.get('reset_reason')==reset0)

    # TB RPC wrapper regression
    tb_res={}
    queries=[
      ('device.info',{"method":"device.info","params":{"id":"d07b-tb-info","version":"1.0","cmd":"device.info","args":{}}},'info'),
      ('config.get',{"method":"config.get","params":{"id":"d07b-tb-cfg","version":"1.0","cmd":"config.get","args":{"domains":["datapipe","uart"]}}},'cfg'),
      ('uart.runtime',{"method":"uart.runtime","params":{"id":"d07b-tb-uart","version":"1.0","cmd":"uart.runtime","args":{}}},'rt'),
    ]
    for cmd,payload,kind in queries:
        await asyncio.sleep(0.3)
        mark=serial_size(); stc,bc,ms=tb_twoway(payload); await asyncio.sleep(0.4)
        seg=serial_since(mark); want=payload['params']['id']; pat=f'"id":"{want}"'
        sresp=None
        for line in seg.splitlines():
            m=re.search(r'rpc resp -> (\S+): (\{.*)$',line)
            if m and m.group(1).startswith('v1/devices/me/rpc/response/') and pat in m.group(2):
                sresp={'topic':m.group(1),'suffix':m.group(1).rsplit('/',1)[-1],'raw':m.group(2)[:220]}
        resp_ok=isinstance(bc,dict) and bc.get('id')==want and type(bc.get('id')) is str and bc.get('ok') is True and isinstance(bc.get('data'),dict)
        if kind=='info' and resp_ok: resp_ok=bool(bc['data'].get('device_id')==EXPECT_DEV and bc['data'].get('build_sha')==EXPECT_SHA)
        if kind=='cfg' and resp_ok: resp_ok=bool((bc['data'].get('datapipe') or {}).get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and (bc['data'].get('uart') or {}).get('uart_baudrate')==115200)
        if kind=='rt' and resp_ok: resp_ok=bool((bc['data'].get('runtime_available') is True) and (bc['data'].get('driver_installed') is True))
        ok=bool(stc==200 and resp_ok and sresp)
        EVTB.add(event='tb_rpc',cmd=cmd,request=mask(payload),http_status=stc,elapsed_ms=ms,response=mask(bc) if isinstance(bc,dict) else str(bc)[:200],serial_response=sresp,ok=ok)
        tb_res[cmd]=ok
        print('TB_RPC',cmd,ok,'http',stc,'suffix',sresp.get('suffix') if sresp else None,flush=True)

    # TB real-time shared attribute live downlink to BLE (route mqtt=2)
    c.clear_data(); lm=c.data_log_mark(); await asyncio.sleep(0.1)
    live=make_payload(96,'D07B|TB|LIVE|',seed='d07btblive')
    stl,bl=set_shared_data(live)
    got=await wait_ble(c,len(live),timeout=4.0,tail=0.2); await asyncio.sleep(0.1); got+=c.take_data()
    notifs=c.data_log_since(lm)
    live_ok=bool(stl==200 and got==live and len(notifs)>0 and sum(x['len'] for x in notifs)==len(live))
    std,bd=delete_shared_data(); await asyncio.sleep(0.3); extra_del=c.take_data(); stg2,attrs2=get_shared_attrs()
    clean_ok=bool(std in (200,204) and stg2==200 and attrs2==[] and len(extra_del)==0)
    EVTB.add(event='tb_live_shared_data',http_status=stl,sent_len=len(live),sent_sha256=sha256(live),got_len=len(got),got_sha256=sha256(got),
             notif_count=len(notifs),first_diff=first_diff(live,got),ok=live_ok,delete_status=std,shared_after=attrs2,clean_ok=clean_ok)
    print('TB_LIVE_ATTR',live_ok,'clean',clean_ok,'http',stl,'got',len(got),flush=True)

    # TB latest telemetry
    tb_age=None; tb_status=None
    try:
        req=urllib.request.Request(tb_base()+f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/values/timeseries",headers={'X-Authorization':'ApiKey '+env('IOTHUB_TB_API_KEY',required=True),'Accept':'application/json'})
        with urllib.request.urlopen(req,timeout=8) as r: tb_status=r.status; data=json.load(r)
        ts=max(int(v.get('ts',0)) for vals in data.values() if isinstance(vals,list) for v in vals if isinstance(v,dict))
        tb_age=round((time.time()*1000-ts)/1000,1)
    except Exception: pass
    tb_all=bool(all(tb_res.values()) and live_ok and clean_ok)
    rec={'event':'final_state','device_info':mask(info),'id_ok':id_ok,'uptime_before':up0,'uptime_after':up1,'reset_reason':d.get('reset_reason'),
         'mqtt':mask(mq1),'mqtt_ok':bool(mq_match and mqtt_conn),'uart':ua,'uart_ok':uart_match,'uart_runtime':{k:rt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},
         'uart_runtime_ok':rt_ok,'uart_frame_reason':reason,'datapipe':dp1,'routes_ok':routes_ok,'network_match_baseline':net_match,
         'network_selected':{k:net.get(k) for k in ('net_mode','sta_use_static')},'shared_attrs_status':stg2,'shared_attrs':attrs2,'shared_attrs_empty':bool(attrs2==[]),
         'tb_rpc_results':tb_res,'tb_live_attr_ok':live_ok,'tb_clean_ok':clean_ok,'tb_latest_age_s':tb_age,'tb_http_status':tb_status,'no_reboot':no_reboot,
         'overall_ok':bool(id_ok and mq_match and mqtt_conn and uart_match and rt_ok and routes_ok and net_match and len(attrs2)==0 and tb_all and no_reboot and tb_age is not None and tb_age<120)}
    EV.add(**rec)
    print('FINAL',json.dumps({k:rec[k] for k in ('overall_ok','id_ok','mqtt_ok','uart_ok','uart_runtime_ok','routes_ok','network_match_baseline','shared_attrs_empty','tb_rpc_results','tb_live_attr_ok','no_reboot','tb_latest_age_s')},ensure_ascii=False),flush=True)
    await c.close()
asyncio.run(main())
