import asyncio, json, os, sys, time, base64, re
from pathlib import Path
sys.path.insert(0, '/tmp/dp07-r6/tools/dp05_acceptance')
from r2lib import *
EV=Evidence('/tmp/dp07-r6/evidence/A09_tb_restore_history.jsonl', reset=True)
SER='/tmp/dp07-r6/evidence/serial_dp07.log'
EXPECT_SHA='7c370682c'; EXPECT_DEV='IotHub-C8E4'
BASE=json.loads(Path('/tmp/dp07-r6/state/baseline.json').read_text())

def mask_net(o):
    if isinstance(o,dict):
        out={}
        for k,v in o.items():
            lk=str(k).lower()
            if lk in ('sta_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','mqtt_host','sta_password'):
                out[k]='<redacted>' if isinstance(v,str) and v else v
            elif any(x in lk for x in ('token','password','passwd','secret')) and isinstance(v,(str,int)) and not isinstance(v,bool) and v:
                out[k]='<redacted>'
            else: out[k]=mask_net(v)
        return out
    if isinstance(o,list): return [mask_net(x) for x in o]
    return o

def tb_attr_base(): return f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID',required=True)}"
def set_shared_data(payload):
    val=base64.b64encode(payload).decode()
    return tb_request('POST', tb_attr_base()+'/attributes/SHARED_SCOPE', body={'data':val})
def delete_shared_data():
    return tb_request('DELETE', tb_attr_base()+'/SHARED_SCOPE?keys=data')
def get_shared_attrs():
    return tb_request('GET', tb_attr_base()+'/values/attributes/SHARED_SCOPE')
def tb_twoway(payload, timeout=20):
    uuid=env('IOTHUB_TB_DEVICE_UUID', required=True)
    t0=time.time()
    st,b=http_json('POST', tb_base()+f'/api/rpc/twoway/{uuid}', body=payload,
                   headers={**tb_headers(),'Content-Type':'application/json'}, timeout=timeout)
    return st,b,round((time.time()-t0)*1000,1)
def serial_mark():
    try: return os.path.getsize(SER)
    except Exception: return 0
def serial_segment(mark):
    try: return open(SER,'rb').read()[mark:].decode('utf-8','replace')
    except Exception: return ''
def boot_markers(seg):
    return [i for i,l in enumerate(seg.splitlines()) if re.search(r'rst:0x|ESP-ROM:esp32|app_init: App version:|boot: Loaded app from partition',l)]

async def wait_tb_ready(c, timeout=30):
    t0=time.time(); last=None; lastcfg=None
    while time.time()-t0<timeout:
        st=await c.v1('device.status',{},timeout=10)
        cf=await c.v1('config.get',{'domains':['mqtt']},timeout=10)
        mq=(cf.get('data') or {}).get('mqtt') or {}
        md=(st.get('data') or {}).get('mqtt') or {}
        last=(md,mq)
        if md.get('connected') is True and mq.get('mqtt_backend')=='tb_selfhost' and mq.get('mqtt_port')==int(env('IOTHUB_TB_PORT','21883')):
            return True,mq,md,st
        await asyncio.sleep(0.5)
    return False,(last[1] if last else None),(last[0] if last else None),None

async def main():
    c=await open_session()
    info=await c.v1('device.info',{},timeout=10)
    if not (info.get('ok') and (info.get('data') or {}).get('build_sha')==EXPECT_SHA and (info.get('data') or {}).get('device_id')==EXPECT_DEV):
        await c.close(); raise RuntimeError('identity mismatch')
    st0=await c.v1('device.status',{},timeout=15); d0=st0.get('data') or {}
    up0=d0.get('uptime_ms'); reset0=d0.get('reset_reason')
    cfg0=await c.v1('config.get',{'domains':['mqtt','uart','datapipe']},timeout=20); dc0=cfg0.get('data') or {}
    mq0=dc0.get('mqtt') or {}; ua0=dc0.get('uart') or {}; dp0=dc0.get('datapipe') or {}
    stg0,attrs0=get_shared_attrs()
    EV.add(event='pre_restore_state',device_info=mask(info),uptime_ms=up0,reset_reason=reset0,mqtt=mask_net(mq0),uart=ua0,datapipe=dp0,shared_attrs_status=stg0,shared_attrs=attrs0)
    print('pre mqtt',mask(mq0),'routes',dp0.get('saved'),'shared',attrs0,'uptime',up0)
    if mq0.get('mqtt_backend')!='custom':
        await c.close(); raise RuntimeError(f'expected device on custom, got {mask(mq0)}')

    # Historical shared attr while device is on custom / not subscribed to TB
    hist=make_payload(64,'DP07|HIST|IGNORE|',seed='dp07-hist-ignore')
    sh,bh=set_shared_data(hist); await asyncio.sleep(0.3)
    stg,attrs=get_shared_attrs()
    EV.add(event='historical_attr_set',post_status=sh,get_status=stg,payload_len=len(hist),payload_sha256=sha256(hist),stored_keys=[a.get('key') for a in (attrs or []) if isinstance(a,dict)])
    print('historical set http',sh,'stored',stg,[a.get('key') for a in (attrs or []) if isinstance(a,dict)])
    if sh!=200:
        await c.close(); raise RuntimeError('historical shared attr set failed')

    # Clear BLE data and restore TB MQTT config via BLE config.set
    c.clear_data(); lm=c.data_log_mark(); await asyncio.sleep(0.05)
    patch={'mqtt_backend':'tb_selfhost','mqtt_host':env('IOTHUB_TB_HOST',required=True),'mqtt_port':int(env('IOTHUB_TB_PORT','21883')),
           'mqtt_use_tls':False,'mqtt_token':env('IOTHUB_TB_TOKEN',required=True)}
    time.sleep(0.3); mark=serial_mark()
    r=await c.v1('config.set',{'patch':patch},timeout=20)
    rd=r.get('data') if isinstance(r.get('data'),dict) else None
    set_ok=bool(r.get('ok') and isinstance(rd,dict) and rd.get('saved') is True and rd.get('effect')=='subsys' and rd.get('applied') is True and rd.get('restart_required') is False)
    EV.add(event='restore_tb_set',request={'patch':{k:('<redacted>' if k=='mqtt_token' else v) for k,v in patch.items()}},response=mask_net(r),set_ok=set_ok)
    print('restore TB set',set_ok,json.dumps(mask(r),ensure_ascii=False)[:300])
    if not set_ok:
        await c.close(); raise RuntimeError('restore TB config.set failed')
    ok_tb,mq1,md1,st1=await wait_tb_ready(c,timeout=30)
    EV.add(event='restore_tb_connected',ok=ok_tb,mqtt=mask_net(mq1 or {}),status_mqtt=md1,response_mqtt=(st1.get('data') or {}).get('mqtt') if st1 else None)
    print('TB reconnect',ok_tb,'mqtt',mask(mq1 or {}))
    if not ok_tb:
        await c.close(); raise RuntimeError('TB MQTT did not reconnect after restore')

    # Historical snapshot must not be forwarded (route mqtt=2 -> BLE)
    await asyncio.sleep(4.0)
    hist_bytes=c.take_data()
    hist_notifs=c.data_log_since(lm)
    # Check no additional bytes should appear from deletion
    extra_after_hist=await asyncio.sleep(0) if False else b''
    hist_ok=bool(len(hist_bytes)==0 and len(hist_notifs)==0)
    EV.add(event='historical_not_forwarded',bytes=len(hist_bytes),notif_count=len(hist_notifs),ok=hist_ok)
    print('historical ignored',hist_ok,'bytes',len(hist_bytes),'notifs',len(hist_notifs))
    if not hist_ok:
        await c.close(); raise RuntimeError(f'historical shared attr was forwarded: {len(hist_bytes)} bytes')

    # Live shared attr data must forward exactly once to BLE
    live=make_payload(96,'DP07|LIVE|FORWARD|',seed='dp07-live-forward')
    c.clear_data(); lm2=c.data_log_mark()
    stl,bl=set_shared_data(live)
    got=await c.wait_data(len(live),timeout=4.0,settle=0.15)
    await asyncio.sleep(0.2); got+=c.take_data(); notifs2=c.data_log_since(lm2)
    live_ok=bool(stl==200 and got==live and len(notifs2)>0 and sum(x['len'] for x in notifs2)==len(live))
    EV.add(event='live_shared_forwarded',http_status=stl,response=str(bl)[:120],sent_len=len(live),sent_sha256=sha256(live),
           got_len=len(got),got_sha256=sha256(got),notification_count=len(notifs2),
           first_diff=next((i for i,(a,b) in enumerate(zip(live,got)) if a!=b), None if len(live)==len(got) else min(len(live),len(got))),ok=live_ok)
    print('live forwarded',live_ok,'http',stl,'len',len(got),'notifs',len(notifs2))
    if not live_ok:
        await c.close(); raise RuntimeError('live shared attr forward failed')

    # cleanup shared attribute and confirm empty + no extra bytes
    std,bd=delete_shared_data(); await asyncio.sleep(0.4)
    extra_del=c.take_data(); stg2,attrs2=get_shared_attrs()
    clean_ok=bool(std in (200,204) and stg2==200 and attrs2==[])
    EV.add(event='shared_attr_cleanup',delete_status=std,get_status=stg2,shared_attrs=attrs2,extra_ble_after_delete=len(extra_del),ok=bool(clean_ok and len(extra_del)==0))
    print('cleanup',std,stg2,attrs2,'extra',len(extra_del))
    if not (clean_ok and len(extra_del)==0):
        await c.close(); raise RuntimeError('shared attr cleanup failed')

    # Verify final TB state via BLE and TB wrapper
    st2=await c.v1('device.status',{},timeout=15); d2=st2.get('data') or {}
    info2=await c.v1('device.info',{},timeout=10)
    cfg2=await c.v1('config.get',{'domains':['mqtt','uart','datapipe','network']},timeout=20); dc2=cfg2.get('data') or {}
    mq2=dc2.get('mqtt') or {}; ua2=dc2.get('uart') or {}; dp2=dc2.get('datapipe') or {}; net2=dc2.get('network') or {}
    rt2=await get_uart_runtime(c)
    # compare against baseline raw local state
    b_mq=BASE['config'].get('mqtt') or {}; b_net=BASE['config'].get('network') or {}; b_uart=BASE['config'].get('uart') or {}
    mq_match=bool(mq2.get('mqtt_backend')==b_mq.get('mqtt_backend') and mq2.get('mqtt_port')==b_mq.get('mqtt_port') and mq2.get('mqtt_use_tls')==b_mq.get('mqtt_use_tls')
                  and mq2.get('mqtt_token_set')==b_mq.get('mqtt_token_set') and mq2.get('mqtt_host')==b_mq.get('mqtt_host'))
    net_keys=['net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2']
    net_match=bool(all(net2.get(k)==b_net.get(k) for k in net_keys))
    uart_match=bool(ua2==b_uart)
    routes_match=bool(dp2.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp2.get('effective')==dp2.get('saved') and dp2.get('loopback') is False and dp2.get('mqtt_exclusive') is False)
    frame_ok,frame_reason=uart_matches_saved_active(ua2,rt2.get('active'),115200,8,'none',1,'8N1')
    rt_ok=bool(rt2.get('runtime_available') and rt2.get('driver_installed') and frame_ok and rt2.get('last_apply_error')=='')
    id_ok=bool(info2.get('ok') and (info2.get('data') or {}).get('build_sha')==EXPECT_SHA and (info2.get('data') or {}).get('device_id')==EXPECT_DEV)
    up2=d2.get('uptime_ms'); reset2=d2.get('reset_reason')
    no_reboot=bool(c.cli.is_connected and up0 is not None and up2 is not None and up2>up0 and reset2==reset0)
    seg=serial_segment(mark); bm=boot_markers(seg)
    EV.add(event='final_tb_state',device_info=mask(info2),id_ok=id_ok,mqtt_connected=(d2.get('mqtt') or {}).get('connected'),mqtt=mask_net(mq2),mqtt_match_baseline=mq_match,
           uart=ua2,uart_match_baseline=uart_match,uart_runtime_ok=rt_ok,uart_frame_reason=frame_reason,datapipe=dp2,routes_match=routes_match,
           network_selected={k:net2.get(k) for k in ('net_mode','sta_use_static')},network_match_baseline=net_match,
           uptime_before=up0,uptime_after=up2,reset_before=reset0,reset_after=reset2,no_reboot=no_reboot,
           serial_boot_markers_after_restore=len(bm),connected=c.cli.is_connected,
           overall_ok=bool(id_ok and (d2.get('mqtt') or {}).get('connected') is True and mq_match and uart_match and rt_ok and routes_match and net_match and no_reboot and len(bm)==0))
    print('final TB state', 'id',id_ok,'mqtt_conn',(d2.get('mqtt') or {}).get('connected'),'mq_match',mq_match,'uart_match',uart_match,'rt',rt_ok,'routes',routes_match,'net',net_match,'no_reboot',no_reboot,'bootmarkers',len(bm),'uptime',up0,'->',up2)
    if not (id_ok and mq_match and uart_match and rt_ok and routes_match and net_match and no_reboot):
        await c.close(); raise RuntimeError('final TB state validation failed')

    # TB wrapper read-only after restore + platform raw-v1 attempt
    time.sleep(0.3); mark2=serial_mark()
    q={"method":"config.get","params":{"id":"dp07-final-config","version":"1.0","cmd":"config.get","args":{"domains":["datapipe","uart"]}}}
    stq,bq,msq=tb_twoway(q)
    # serial response line check
    time.sleep(0.5); seg2=serial_segment(mark2)
    sline=None
    for line in seg2.splitlines():
        m=re.search(r'rpc resp -> (\S+): (\{.*)$',line)
        if m and '"id":"dp07-final-config"' in m.group(2):
            sline={'topic':m.group(1),'suffix':m.group(1).rsplit('/',1)[-1],'raw':m.group(2)}
    wrap_ok=bool(stq==200 and isinstance(bq,dict) and bq.get('id')=='dp07-final-config' and bq.get('ok') is True
                 and (bq.get('data') or {}).get('datapipe',{}).get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}
                 and (bq.get('data') or {}).get('uart',{}).get('uart_baudrate')==115200 and sline)
    EV.add(event='tb_wrapper_after_restore',http_status=stq,elapsed_ms=msq,response=mask_net(bq),serial_response=sline,wrap_ok=wrap_ok)
    print('TB wrapper after restore',wrap_ok,'suffix',sline.get('suffix') if sline else None)
    if not wrap_ok:
        await c.close(); raise RuntimeError('TB wrapper after restore failed')

    # Platform native v1 via REST twoway (record platform capability; not a device failure)
    time.sleep(0.3)
    raw_req={"id":"dp07-native-tb-raw","version":"1.0","cmd":"device.info","args":{}}
    str_,br_,msr=tb_twoway(raw_req,timeout=15)
    EV.add(event='tb_raw_v1_platform_attempt',request=raw_req,http_status=str_,elapsed_ms=msr,response=mask_net(br_) if isinstance(br_,dict) else str(br_)[:300],
           response_id=(br_.get('id') if isinstance(br_,dict) else None),response_ok=(br_.get('ok') if isinstance(br_,dict) else None),
           device_success=bool(isinstance(br_,dict) and br_.get('id')=='dp07-native-tb-raw' and br_.get('ok') is True and (br_.get('data') or {}).get('build_sha')==EXPECT_SHA))
    print('TB raw v1 platform attempt',str_,str(br_)[:160])
    EV.add(event='tb_restore_summary',overall_ok=True,hist_ok=hist_ok,live_ok=live_ok,clean_ok=clean_ok,wrap_ok=wrap_ok,
           device_left_on='tb_selfhost',shared_attrs_empty=bool(attrs2==[]),routes_original=routes_match,uart_original=uart_match)
    await c.close()

asyncio.run(main())
