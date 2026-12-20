import asyncio,json,os,sys,time
from pathlib import Path
sys.path.insert(0,'/tmp/dp07-r01-device-20261221')
from dp07a_lib import *
ROOT=Path('/tmp/dp07-r01-device-20261221'); EV=Evidence(str(ROOT/'evidence/stageA_postflash_verify.jsonl'),reset=True)
BASE=json.loads((ROOT/'state/baseline.json').read_text())
async def main():
    serial_mark=serial_size(); c=await open_session(); await c.login()
    info=await c.v1('device.info',{},timeout=10); d=info.get('data') or {}
    id_ok=bool(info.get('ok') and d.get('device_id')==EXPECT_DEV and d.get('build_sha')==EXPECT_SHA and d.get('firmware')==EXPECT_VER)
    st=await c.v1('device.status',{},timeout=15); sd=st.get('data') or {}
    EV.add(event='postflash_identity',device_info=mask(info),id_ok=id_ok,expected={'device_id':EXPECT_DEV,'build_sha':EXPECT_SHA,'firmware':EXPECT_VER},uptime_ms=sd.get('uptime_ms'),reset_reason=sd.get('reset_reason'),ble_mtu=(sd.get('ble') or {}).get('mtu'))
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
    mq_cfg_ok=bool(all(mq.get(k)==bmq.get(k) for k in mq_keys)); mq_conn_ok=bool((sd.get('mqtt') or {}).get('connected') is True)
    net_cfg_ok=bool(all(net.get(k)==bnet.get(k) for k in net_keys)); net_up=bool((sd.get('network') or {}).get('sta_connected') is True and (sd.get('network') or {}).get('sta_has_ip') is True)
    bt_cfg_ok=bool(bt.get('bt_device_name')==bbt.get('bt_device_name') and bt.get('bt_role')==bbt.get('bt_role') and bt.get('runtime_mode')==bbt.get('runtime_mode'))
    uuid=env('IOTHUB_TB_DEVICE_UUID',required=True); stg,attrs=tb_request('GET',f'/api/plugins/telemetry/DEVICE/{uuid}/values/attributes/SHARED_SCOPE'); attrs_ok=bool(stg==200 and attrs==[])
    cfg_ok=bool(route_ok and uart_cfg_ok and rt_ok and mq_cfg_ok and mq_conn_ok and net_cfg_ok and net_up and bt_cfg_ok and attrs_ok)
    EV.add(event='config_preserved',routes=dp,routes_ok=route_ok,uart=ua,uart_config_matches_baseline=uart_cfg_ok,uart_runtime={k:rt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error','rx_sequence','tx_sequence','last_bytes_sent','last_send_at_ms','last_tx_encoding','last_tx_preview')},uart_frame_ok=frame_ok,uart_frame_reason=frame_reason,uart_runtime_ok=rt_ok,mqtt=mask_net(mq),mqtt_config_matches_baseline=mq_cfg_ok,mqtt_connected=mq_conn_ok,network_config_matches_baseline=net_cfg_ok,bluetooth_config_matches_baseline=bt_cfg_ok,shared_attrs_http=stg,shared_attrs=attrs,shared_attrs_empty=attrs_ok,config_ok=cfg_ok)
    # short stability check 5s
    checks=[]
    for i in range(3):
        await asyncio.sleep(2.0)
        stx=await c.v1('device.status',{},timeout=10); dx=stx.get('data') or {}
        checks.append({'host_s':2*(i+1),'uptime_ms':dx.get('uptime_ms'),'reset_reason':dx.get('reset_reason'),'mqtt_connected':(dx.get('mqtt') or {}).get('connected'),'sta_connected':(dx.get('network') or {}).get('sta_connected'),'ok':bool(dx.get('uptime_ms') and dx.get('uptime_ms')> (sd.get('uptime_ms') or 0) and dx.get('mqtt',{}).get('connected') is True)})
    rt2=await get_uart_runtime(c)
    ok=bool(id_ok and cfg_ok and all(x.get('ok') for x in checks))
    EV.add(event='summary',phase='A_flash_and_config_preserved_r01',overall_ok=ok,identity_ok=id_ok,config_preserved_ok=cfg_ok,stability_checks=checks,uart_counters_start={k:rt2.get(k) for k in ('rx_sequence','tx_sequence','last_bytes_sent','last_send_at_ms','last_tx_encoding','last_tx_preview')},bin_sha256=sha256((ROOT/'artifacts/iothub.bin').read_bytes()))
    print(json.dumps({'ok':ok,'identity_ok':id_ok,'config_preserved':cfg_ok,'startup_checks':checks,'uart_counters_start':{k:rt2.get(k) for k in ('rx_sequence','tx_sequence','last_bytes_sent','last_send_at_ms','last_tx_encoding','last_tx_preview')}},ensure_ascii=False),flush=True)
    await c.close(); return ok
ok=asyncio.run(main()); sys.exit(0 if ok else 2)
