import asyncio, json, os, sys, time, hashlib, re
from pathlib import Path
sys.path.insert(0,'/tmp/dp07c-rc-20261220')
from dp07a_lib import *

ROOT=Path('/tmp/dp07c-rc-20261220'); EV=Evidence(str(ROOT/'evidence/stageA_flash_verify_rc.jsonl'), reset=True)
BASE=json.loads((ROOT/'state/baseline.json').read_text())

def analyze_serial_errors(text):
    pats=['Guru Meditation','WDT','panic','abort','assert failed','backtrace','rst:0x','ESP-ROM','app_init','boot: Loaded']
    lines=[l for l in text.splitlines() if any(p in l for p in pats)]
    return lines

async def main():
    serial_mark=serial_size()
    c=await open_session(); await c.login()
    info=await c.v1('device.info',{},timeout=10); d=info.get('data') or {}
    id_ok=bool(info.get('ok') and d.get('device_id')==EXPECT_DEV and d.get('build_sha')==EXPECT_SHA and d.get('firmware')==EXPECT_VER)
    st=await c.v1('device.status',{},timeout=15); sd=st.get('data') or {}
    up0=sd.get('uptime_ms'); reset0=sd.get('reset_reason')
    EV.add(event='postflash_identity',device_info=mask(info),id_ok=id_ok,expected={'device_id':EXPECT_DEV,'build_sha':EXPECT_SHA,'firmware':EXPECT_VER},uptime_ms=up0,reset_reason=reset0,ble_connected=bool((sd.get('ble') or {}).get('connected')),ble_mtu=(sd.get('ble') or {}).get('mtu'))
    # config baseline preservation
    cfg=await c.v1('config.get',{'domains':['datapipe','uart','mqtt','network','bluetooth']},timeout=20); cd=cfg.get('data') or {}
    rt=await get_uart_runtime(c)
    bcfg=BASE['config']; dp=cd.get('datapipe') or {}; ua=cd.get('uart') or {}; mq=cd.get('mqtt') or {}; net=cd.get('network') or {}; bt=cd.get('bluetooth') or {}
    bdp=bcfg.get('datapipe') or {}; bua=bcfg.get('uart') or {}; bmq=bcfg.get('mqtt') or {}; bnet=bcfg.get('network') or {}; bbt=bcfg.get('bluetooth') or {}
    net_keys=['net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2']
    mq_keys=['mqtt_backend','mqtt_host','mqtt_port','mqtt_use_tls','mqtt_token_set']
    route_ok=bool(dp.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp.get('effective')==dp.get('saved') and dp.get('loopback') is False)
    uart_cfg_ok=bool(ua==bua)
    frame_ok,frame_reason=uart_matches_saved_active(ua,rt.get('active'),115200,8,'none',1,'8N1')
    rt_ok=bool(rt.get('runtime_available') and rt.get('driver_installed') and rt.get('active') and frame_ok and rt.get('last_apply_error')=='')
    mq_cfg_ok=bool(all(mq.get(k)==bmq.get(k) for k in mq_keys))
    mq_conn_ok=bool((sd.get('mqtt') or {}).get('connected') is True)
    net_cfg_ok=bool(all(net.get(k)==bnet.get(k) for k in net_keys))
    net_up=bool((sd.get('network') or {}).get('sta_connected') is True and (sd.get('network') or {}).get('sta_has_ip') is True)
    bt_cfg_ok=bool(bt.get('bt_device_name')==bbt.get('bt_device_name') and bt.get('bt_role')==bbt.get('bt_role') and bt.get('runtime_mode')==bbt.get('runtime_mode'))
    uuid=env('IOTHUB_TB_DEVICE_UUID',required=True); stg,attrs=tb_request('GET',f'/api/plugins/telemetry/DEVICE/{uuid}/values/attributes/SHARED_SCOPE')
    attrs_ok=bool(stg==200 and attrs==[])
    cfg_ok=bool(route_ok and uart_cfg_ok and rt_ok and mq_cfg_ok and mq_conn_ok and net_cfg_ok and net_up and bt_cfg_ok and attrs_ok)
    EV.add(event='nvs_preserved_config',routes=dp,routes_ok=route_ok,uart=ua,uart_config_matches_baseline=uart_cfg_ok,uart_runtime={k:rt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},uart_frame_ok=frame_ok,uart_frame_reason=frame_reason,uart_runtime_ok=rt_ok,mqtt=mask_net(mq),mqtt_config_matches_baseline=mq_cfg_ok,mqtt_connected=mq_conn_ok,network_selected={'sta_connected':(sd.get('network') or {}).get('sta_connected'),'sta_has_ip':(sd.get('network') or {}).get('sta_has_ip'),'cfg_state':(sd.get('network') or {}).get('cfg_state')},network_config_matches_baseline=net_cfg_ok,bluetooth_config_matches_baseline=bt_cfg_ok,shared_attrs_http=stg,shared_attrs=attrs,shared_attrs_empty=attrs_ok,config_ok=cfg_ok)
    # 70s startup observation via BLE status (token TTL 600s; total ~70s)
    checks=[]; t0=time.monotonic(); last_up=up0
    if not up0 or up0>70000:
        # already past 70s due delay; still check stable over short window
        target_wait=0
    else:
        target_wait=70000-up0
    while time.monotonic()-t0 < max(5.0, target_wait/1000.0 + 1.0):
        await asyncio.sleep(5.0)
        try:
            stx=await c.v1('device.status',{},timeout=12); dx=stx.get('data') or {}
            upx=dx.get('uptime_ms'); resetx=dx.get('reset_reason')
            okx=bool(stx.get('ok') and upx is not None and last_up is not None and upx>last_up and resetx==reset0 and c.cli.is_connected and (dx.get('mqtt') or {}).get('connected') is True and (dx.get('network') or {}).get('sta_connected') is True)
            checks.append({'host_elapsed_s':round(time.monotonic()-t0,2),'uptime_ms':upx,'reset_reason':resetx,'mqtt_connected':(dx.get('mqtt') or {}).get('connected'),'sta_connected':(dx.get('network') or {}).get('sta_connected'),'ok':okx})
            if upx is not None: last_up=upx
            if not okx: break
        except Exception as e:
            checks.append({'host_elapsed_s':round(time.monotonic()-t0,2),'ok':False,'error':f'{type(e).__name__}: {e}'}); break
    # final recheck identity/config after 70s
    info2=await c.v1('device.info',{},timeout=10); d2=info2.get('data') or {}
    id2_ok=bool(info2.get('ok') and d2.get('device_id')==EXPECT_DEV and d2.get('build_sha')==EXPECT_SHA and d2.get('firmware')==EXPECT_VER)
    st2=await c.v1('device.status',{},timeout=15); sd2=st2.get('data') or {}; up2=sd2.get('uptime_ms'); reset2=sd2.get('reset_reason')
    cfg2=await c.v1('config.get',{'domains':['datapipe','uart','mqtt']},timeout=15); c2=cfg2.get('data') or {}
    final_cfg_ok=bool((c2.get('datapipe') or {}).get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and (c2.get('datapipe') or {}).get('effective')==(c2.get('datapipe') or {}).get('saved') and (c2.get('datapipe') or {}).get('loopback') is False and (c2.get('uart') or {})==bua and all((c2.get('mqtt') or {}).get(k)==bmq.get(k) for k in mq_keys) and (sd2.get('mqtt') or {}).get('connected') is True and (sd2.get('network') or {}).get('sta_connected') is True and (sd2.get('network') or {}).get('sta_has_ip') is True)
    started_70=bool(up2 is not None and up2>=70000 and reset2==reset0 and all(x.get('ok') for x in checks) and len(checks)>=1)
    serial_txt=serial_since(serial_mark); s_lines=analyze_serial_errors(serial_txt)
    (ROOT/'evidence/stageA_serial_since_postflash.log').write_text(serial_txt.replace('\r',''),encoding='utf-8')
    ok=bool(id_ok and cfg_ok and checks and all(x.get('ok') for x in checks) and id2_ok and final_cfg_ok and started_70)
    EV.add(event='startup_70s',checks=checks,uptime_start_ms=up0,uptime_final_ms=up2,reset_reason_start=reset0,reset_reason_final=reset2,identity_recheck_ok=id2_ok,final_config_ok=final_cfg_ok,uptime_reached_70s=started_70,serial_error_or_boot_lines=s_lines[:50],ok=ok)
    EV.add(event='summary',phase='A_flash_and_70s_startup',overall_ok=ok,flash_image='1.3-16fe94a7',build_sha=EXPECT_SHA,bin_sha256=sha256((ROOT/'artifacts/iothub.bin').read_bytes()),nvs_preserved_ok=cfg_ok,identity_ok=id2_ok,startup_70s_ok=started_70)
    print(json.dumps({'ok':ok,'identity_ok':id_ok,'config_preserved':cfg_ok,'startup_checks':len(checks),'all_checks_ok':all(x.get('ok') for x in checks),'final_identity':id2_ok,'final_config':final_cfg_ok,'uptime_start':up0,'uptime_final':up2,'reset_start':reset0,'reset_final':reset2,'bin_sha256':sha256((ROOT/'artifacts/iothub.bin').read_bytes())},ensure_ascii=False),flush=True)
    await c.close(); return ok
ok=asyncio.run(main()); sys.exit(0 if ok else 2)
