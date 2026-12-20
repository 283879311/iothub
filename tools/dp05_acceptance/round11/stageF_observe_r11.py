import asyncio, sys, json, time, hashlib, re, urllib.request, traceback
from pathlib import Path
from bleak import BleakClient
sys.path.insert(0, '/tmp/dp07c-r11-20261220')
from dp07a_lib import *

EVT=Evidence('/tmp/dp07c-r11-20261220/evidence/stageF_telemetry_r11.jsonl', reset=True)
EVB=Evidence('/tmp/dp07c-r11-20261220/evidence/stageF_ble_status_r11.jsonl', reset=True)
EVCTL=Evidence('/tmp/dp07c-r11-20261220/evidence/stageF_control_r11.jsonl', reset=True)
RAW=Path('/tmp/dp07c-r11-20261220/evidence/stageF_raw'); RAW.mkdir(parents=True,exist_ok=True)
BASE=json.loads(Path('/tmp/dp07c-r11-20261220/state/baseline.json').read_text())
ROUTE_WANT={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}
NET_KEYS=['net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2']
BOOT_RE=re.compile(r'rst:0x|ESP-ROM:esp32|app_init: App version:|boot: Loaded app from partition')

def redact_macs(s):
    s=re.sub(r'(?i)(?<![0-9a-f])([0-9a-f]{2}:){5}[0-9a-f]{2}(?![0-9a-f])','<mac>',s)
    s=re.sub(r'(?i)iothub-[0-9a-f]{12}','iothub-<mac>',s)
    return s
class DiagBleClient(BleClient):
    def __init__(self, cli, address):
        super().__init__(cli, address); self.raw_notifs=[]; self.conn_gen=0

def tb_telemetry_once():
    uuid=env('IOTHUB_TB_DEVICE_UUID',required=True)
    req=urllib.request.Request(tb_base()+f'/api/plugins/telemetry/DEVICE/{uuid}/values/timeseries',headers={'X-Authorization':'ApiKey '+env('IOTHUB_TB_API_KEY',required=True),'Accept':'application/json'})
    t0=time.time()
    with urllib.request.urlopen(req,timeout=12) as r:
        status=r.status; data=json.load(r)
    latest=None; count=0
    for k,vals in (data or {}).items():
        if not isinstance(vals,list): continue
        for v in vals:
            if isinstance(v,dict) and 'ts' in v:
                count+=1
                ts=int(v.get('ts',0))
                if latest is None or ts>latest: latest=ts
    if latest is None: raise RuntimeError('no telemetry timestamps')
    return {'http_status':status,'latest_ts_ms':latest,'age_s':round(time.time()-latest/1000.0,2),'points':count,'query_elapsed_ms':round((time.time()-t0)*1000,1)}
def get_shared_attrs():
    return tb_request('GET',f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/values/attributes/SHARED_SCOPE")
async def sleep_until(target_ns,fail_event):
    while True:
        now=time.monotonic_ns()
        if now>=target_ns: return
        if fail_event.is_set(): return
        await asyncio.sleep(min(0.5,max(0.01,(target_ns-now)/1e9)))

async def main():
    c=None; failed=None; obs_failed=None; telemetry=[]; blestatus=[]
    try:
        addr=env('IOTHUB_BLE_ADDR',required=True); cli=BleakClient(addr,timeout=15); await cli.connect()
        c=DiagBleClient(cli,addr); c.conn_gen=1
        await cli.start_notify(CMD_TX,c._on_cmd); await cli.start_notify(DATA_TX,c._on_data); await asyncio.sleep(0.15); await c.login()
        await check_identity(c,EVCTL)
        st0=await c.v1('device.status',{},timeout=15); d0=st0.get('data') or {}; up0=d0.get('uptime_ms'); reset0=d0.get('reset_reason')
        cfg0=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20); dc0=cfg0.get('data') or {}
        ua0=dc0.get('uart') or {}; dp0=dc0.get('datapipe') or {}; mq0=dc0.get('mqtt') or {}; net0=dc0.get('network') or {}
        rt0=await get_uart_runtime(c)
        frame0,reason0=uart_matches_saved_active(ua0,rt0.get('active'),115200,8,'none',1,'8N1')
        rt0_ok=bool(rt0.get('runtime_available') and rt0.get('driver_installed') and frame0 and rt0.get('last_apply_error')=='')
        base=BASE['config']; bnet=base.get('network') or {}; bmq=base.get('mqtt') or {}; bua=base.get('uart') or {}
        stg0,attrs0=await asyncio.to_thread(get_shared_attrs)
        net0_match=all(net0.get(k)==bnet.get(k) for k in NET_KEYS)
        mq0_match=all(mq0.get(k)==bmq.get(k) for k in ('mqtt_backend','mqtt_host','mqtt_port','mqtt_use_tls','mqtt_token_set'))
        pre_ok=bool(dp0.get('saved')==ROUTE_WANT and dp0.get('effective')==ROUTE_WANT and dp0.get('loopback') is False and ua0==bua and rt0_ok and mq0.get('mqtt_backend')=='tb_selfhost' and mq0.get('mqtt_port')==21883 and mq0.get('mqtt_token_set') is True and (d0.get('mqtt') or {}).get('connected') is True and net0_match and mq0_match and stg0==200 and attrs0==[])
        EVCTL.add(event='pre_observation',uptime_ms=up0,reset_reason=reset0,uart=ua0,uart_runtime={k:rt0.get(k) for k in ('runtime_available','baudrate','active','driver_installed','last_apply_error')},uart_frame_ok=frame0,uart_frame_reason=reason0,routes=dp0,uart_match_baseline=bool(ua0==bua),mqtt_match_baseline=mq0_match,mqtt_connected=(d0.get('mqtt') or {}).get('connected'),network_match_baseline=net0_match,shared_attrs_status=stg0,shared_attrs=attrs0,shared_attrs_empty=bool(attrs0==[]),ok=pre_ok)
        if not pre_ok: raise RuntimeError('Stage F pre-observation baseline mismatch')
        base_tel=await asyncio.to_thread(tb_telemetry_once)
        EVCTL.add(event='pre_telemetry',**base_tel)
        obs_mark=serial_size(); t_start=time.monotonic_ns(); fail_event=asyncio.Event()
        last_ts={'v':base_tel['latest_ts_ms']}; prev_up={'v':up0}
        async def telemetry_loop():
            nonlocal obs_failed
            try:
                for i in range(40):
                    await sleep_until(t_start+15_000_000_000*(i+1),fail_event)
                    if fail_event.is_set(): return
                    sched_s=15*(i+1); t_host=time.monotonic_ns()
                    try: tel=await asyncio.to_thread(tb_telemetry_once)
                    except Exception as e:
                        rec={'event':'telemetry_check','index':i+1,'scheduled_s':sched_s,'host_rel_s':round((t_host-t_start)/1e9,3),'ok':False,'error':f'{type(e).__name__}: {e}'}
                        EVT.add(**rec); telemetry.append(rec); obs_failed=rec; fail_event.set(); return
                    advanced=bool(tel['latest_ts_ms']>last_ts['v']); prev=last_ts['v']; last_ts['v']=tel['latest_ts_ms']
                    rec={'event':'telemetry_check','index':i+1,'scheduled_s':sched_s,'host_rel_s':round((t_host-t_start)/1e9,3),**tel,'previous_latest_ts_ms':prev,'advanced':advanced,'ok':bool(tel['http_status']==200 and advanced and tel['age_s']<60)}
                    EVT.add(**rec); telemetry.append(rec)
                    if not rec['ok']: obs_failed=rec; fail_event.set(); return
            except Exception as e:
                rec={'event':'telemetry_loop_exception','error':f'{type(e).__name__}: {e}','traceback':traceback.format_exc()}; EVT.add(**rec); obs_failed=rec; fail_event.set()
        async def ble_loop():
            nonlocal obs_failed
            try:
                for i in range(10):
                    await sleep_until(t_start+60_000_000_000*(i+1),fail_event)
                    if fail_event.is_set(): return
                    sched_s=60*(i+1); t_host=time.monotonic_ns()
                    if not c.cli.is_connected:
                        rec={'event':'ble_status_check','index':i+1,'scheduled_s':sched_s,'host_rel_s':round((t_host-t_start)/1e9,3),'ok':False,'error':'BLE disconnected'}; EVB.add(**rec); blestatus.append(rec); obs_failed=rec; fail_event.set(); return
                    try:
                        # firmware auth token TTL is 600 s; refresh login before each status query
                        await c.login()
                        sr=await c.v1('device.status',{},timeout=12)
                    except Exception as e:
                        rec={'event':'ble_status_check','index':i+1,'scheduled_s':sched_s,'host_rel_s':round((t_host-t_start)/1e9,3),'ok':False,'error':f'{type(e).__name__}: {e}'}; EVB.add(**rec); blestatus.append(rec); obs_failed=rec; fail_event.set(); return
                    d=sr.get('data') or {}; up=d.get('uptime_ms'); reset=d.get('reset_reason'); mq=d.get('mqtt') or {}; net=d.get('network') or {}
                    ok=bool(sr.get('ok') and up is not None and prev_up['v'] is not None and up>prev_up['v'] and reset==reset0 and mq.get('connected') is True and net.get('sta_connected') is True and net.get('sta_has_ip') is True)
                    rec={'event':'ble_status_check','index':i+1,'scheduled_s':sched_s,'host_rel_s':round((t_host-t_start)/1e9,3),'uptime_ms':up,'uptime_prev_ms':prev_up['v'],'reset_reason':reset,'reset_reason_start':reset0,'mqtt_connected':mq.get('connected'),'mqtt_outbox':mq.get('outbox'),'mqtt_last_error':mq.get('last_error'),'network_selected':{k:net.get(k) for k in ('sta_connected','sta_has_ip','cfg_state','mqtt_connected')},'ok':ok}
                    EVB.add(**rec); blestatus.append(rec)
                    if up is not None: prev_up['v']=up
                    if not ok: obs_failed=rec; fail_event.set(); return
            except Exception as e:
                rec={'event':'ble_loop_exception','error':f'{type(e).__name__}: {e}','traceback':traceback.format_exc()}; EVB.add(**rec); obs_failed=rec; fail_event.set()
        t1=asyncio.create_task(telemetry_loop()); t2=asyncio.create_task(ble_loop())
        await asyncio.gather(t1,t2)
        obs_end=time.monotonic_ns(); obs_duration_s=round((obs_end-t_start)/1e9,3)
        seg=serial_since(obs_mark)
        boot_lines=[redact_macs(l) for l in seg.splitlines() if BOOT_RE.search(l)]
        ble_disc=[redact_macs(l) for l in seg.splitlines() if 'central disconnected' in l]
        mqtt_disc=[redact_macs(l) for l in seg.splitlines() if re.search(r'MQTT_EVENT_DISCONNECTED|mqtt.*disconnected|MQTT.*disconnect',l,re.I)]
        net_disc=[redact_macs(l) for l in seg.splitlines() if re.search(r'sta.*disconnect|wifi.*disconnect|lost ip|disconnected reason',l,re.I) and 'central disconnected' not in l]
        serial_events={'event':'observation_serial_scan','obs_mark':obs_mark,'obs_end_file_size':serial_size(),'observed_duration_s':obs_duration_s,'boot_marker_count':len(boot_lines),'ble_central_disconnect_count':len(ble_disc),'mqtt_disconnect_count':len(mqtt_disc),'network_disconnect_count':len(net_disc),'boot_lines':boot_lines[:20],'ble_disconnect_lines':ble_disc[:20],'mqtt_disconnect_lines':mqtt_disc[:20],'network_disconnect_lines':net_disc[:20]}
        EVCTL.add(**serial_events)
        (RAW/'observation_serial_events.json').write_text(json.dumps(serial_events,ensure_ascii=False,indent=1),encoding='utf-8')
        (RAW/'observation_serial_events.jsonl').write_text('\n'.join(json.dumps({'type':k,'line':l},ensure_ascii=False) for k,arr in [('boot',boot_lines),('ble_disconnect',ble_disc),('mqtt_disconnect',mqtt_disc),('network_disconnect',net_disc)] for l in arr)+'\n',encoding='utf-8')
        (RAW/'telemetry_samples.jsonl').write_text('\n'.join(json.dumps(x,ensure_ascii=False) for x in telemetry)+('\n' if telemetry else ''),encoding='utf-8')
        (RAW/'ble_status_samples.jsonl').write_text('\n'.join(json.dumps(x,ensure_ascii=False) for x in blestatus)+('\n' if blestatus else ''),encoding='utf-8')
        obs_ok=bool(obs_failed is None and len(telemetry)==40 and len(blestatus)==10 and all(x['ok'] for x in telemetry) and all(x['ok'] for x in blestatus) and obs_duration_s>=599.0 and len(boot_lines)==0 and len(ble_disc)==0 and len(mqtt_disc)==0 and len(net_disc)==0)
        EVCTL.add(event='observation_summary',telemetry_checks=len(telemetry),telemetry_ok=sum(1 for x in telemetry if x['ok']),ble_checks=len(blestatus),ble_ok=sum(1 for x in blestatus if x['ok']),duration_s=obs_duration_s,serial_boot_markers=len(boot_lines),serial_ble_disconnects=len(ble_disc),serial_mqtt_disconnects=len(mqtt_disc),serial_network_disconnects=len(net_disc),failed=(obs_failed is not None),failed_event=obs_failed,ok=obs_ok)
        # Final independent readback (read-only); refresh login because TTL is 600 s
        await c.login()
        stf=await c.v1('device.status',{},timeout=15); df=stf.get('data') or {}
        infof=await c.v1('device.info',{},timeout=10)
        cf=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20); dcf=cf.get('data') or {}
        uaf=dcf.get('uart') or {}; dpf=dcf.get('datapipe') or {}; mqf=dcf.get('mqtt') or {}; netf=dcf.get('network') or {}
        rtf=await get_uart_runtime(c)
        framef,reasonf=uart_matches_saved_active(uaf,rtf.get('active'),115200,8,'none',1,'8N1')
        rtf_ok=bool(rtf.get('runtime_available') and rtf.get('driver_installed') and rtf.get('active') and framef and rtf.get('last_apply_error')=='')
        stgf,attrsf=await asyncio.to_thread(get_shared_attrs)
        try: final_tel=await asyncio.to_thread(tb_telemetry_once)
        except Exception as e: final_tel={'error':f'{type(e).__name__}: {e}','age_s':None}
        idf_ok=bool(infof.get('ok') and (infof.get('data') or {}).get('device_id')==EXPECT_DEV and (infof.get('data') or {}).get('build_sha')==EXPECT_SHA and (infof.get('data') or {}).get('firmware')==EXPECT_VER)
        routesf_ok=bool(dpf.get('saved')==ROUTE_WANT and dpf.get('effective')==ROUTE_WANT and dpf.get('loopback') is False)
        uartf_ok=bool(uaf==bua and rtf_ok)
        mqf_ok=bool(all(mqf.get(k)==bmq.get(k) for k in ('mqtt_backend','mqtt_host','mqtt_port','mqtt_use_tls','mqtt_token_set')) and (df.get('mqtt') or {}).get('connected') is True)
        netf_ok=bool(all(netf.get(k)==bnet.get(k) for k in NET_KEYS))
        attrsf_ok=bool(stgf==200 and attrsf==[])
        no_reboot_final=bool(df.get('uptime_ms') is not None and up0 is not None and df.get('uptime_ms')>up0 and df.get('reset_reason')==reset0)
        final_ok=bool(idf_ok and routesf_ok and uartf_ok and mqf_ok and netf_ok and attrsf_ok and no_reboot_final and final_tel.get('age_s') is not None and final_tel.get('age_s',999)<120)
        recf={'event':'final_independent_readback','device_info':mask(infof),'id_ok':idf_ok,'uptime_ms_start':up0,'uptime_ms_final':df.get('uptime_ms'),'reset_reason_start':reset0,'reset_reason_final':df.get('reset_reason'),'no_reboot':no_reboot_final,'uart_saved':uaf,'uart_saved_match_baseline':bool(uaf==bua),'uart_runtime':{k:rtf.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},'uart_frame_ok':framef,'uart_frame_reason':reasonf,'uart_ok':uartf_ok,'routes':dpf,'routes_ok':routesf_ok,'mqtt':mask_net(mqf),'mqtt_connected':(df.get('mqtt') or {}).get('connected'),'mqtt_match_baseline':mqf_ok,'network_match_baseline':netf_ok,'network_selected':{k:mask_net({'v':netf.get(k)})['v'] for k in ('net_mode','sta_use_static')},'shared_attrs_status':stgf,'shared_attrs':attrsf,'shared_attrs_empty':attrsf_ok,'telemetry_final':final_tel,'overall_ok':final_ok}
        EVCTL.add(**recf)
        overall=bool(obs_ok and final_ok)
        EVCTL.add(event='summary',phase='F_observe_600s_round11',overall_ok=overall,observation_ok=obs_ok,final_readback_ok=final_ok,telemetry_checks=len(telemetry),ble_checks=len(blestatus),duration_s=obs_duration_s,failed=(not overall),note='600 s online observation: 40 TB telemetry checks every 15 s, 10 BLE device.status checks every 60 s, serial scan for reset/disconnect events, final independent readback.')
        print('SUMMARY',json.dumps({'overall_ok':overall,'observation_ok':obs_ok,'final_ok':final_ok,'duration_s':obs_duration_s,'tel':len(telemetry),'ble':len(blestatus),'final_tel_age_s':final_tel.get('age_s')},ensure_ascii=False),flush=True)
        return overall
    except Exception as e:
        failed={'event':'exception','error':f'{type(e).__name__}: {e}','traceback':traceback.format_exc()}; EVCTL.add(**failed); print('EXCEPTION',failed['error'],flush=True); traceback.print_exc(); return False
    finally:
        if c is not None:
            try: await c.close()
            except Exception: pass
ok=asyncio.run(main()); sys.exit(0 if ok else 2)
