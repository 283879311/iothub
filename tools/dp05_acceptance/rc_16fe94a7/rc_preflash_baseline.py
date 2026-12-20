import asyncio, json, os, sys, time, hashlib, re, urllib.request
from pathlib import Path
sys.path.insert(0,'/tmp/dp07c-rc-20261220')
from dp07a_lib import *

ROOT=Path('/tmp/dp07c-rc-20261220')
EV=Evidence(str(ROOT/'evidence/preflash_baseline.jsonl'), reset=True)
EXPECT_OLD={'device_id':'IotHub-C8E4','build_sha':'9a7f2504c','firmware':'1.3-c0c212ba-dirty'}

def mask_deep(o):
    return mask_net(o)

async def main():
    c=await open_session(); await c.login()
    info=await c.v1('device.info',{},timeout=10); d=info.get('data') or {}
    id_ok=bool(info.get('ok') and d.get('device_id')==EXPECT_OLD['device_id'] and d.get('build_sha')==EXPECT_OLD['build_sha'] and d.get('firmware')==EXPECT_OLD['firmware'])
    st=await c.v1('device.status',{},timeout=15); st_data=st.get('data') or {}
    cfg=await c.v1('config.get',{'domains':['datapipe','uart','mqtt','network','bluetooth']},timeout=20); cfg_data=cfg.get('data') or {}
    rt=await get_uart_runtime(c)
    uuid=env('IOTHUB_TB_DEVICE_UUID',required=True)
    stg,attrs=tb_request('GET',f'/api/plugins/telemetry/DEVICE/{uuid}/values/attributes/SHARED_SCOPE')
    dp=cfg_data.get('datapipe') or {}; ua=cfg_data.get('uart') or {}; mq=cfg_data.get('mqtt') or {}; net=cfg_data.get('network') or {}
    frame_ok,frame_reason=uart_matches_saved_active(ua,rt.get('active'),115200,8,'none',1,'8N1')
    rt_ok=bool(rt.get('runtime_available') and rt.get('driver_installed') and rt.get('active') and frame_ok and rt.get('last_apply_error')=='')
    route_ok=bool(dp.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp.get('effective')==dp.get('saved') and dp.get('loopback') is False)
    mq_ok=bool(mq.get('mqtt_backend')=='tb_selfhost' and mq.get('mqtt_port')==21883 and mq.get('mqtt_use_tls') is False and mq.get('mqtt_token_set') is True and (st_data.get('mqtt') or {}).get('connected') is True)
    uart_ok=bool(ua.get('uart_baudrate')==115200 and ua.get('uart_data_bits')==8 and ua.get('uart_stop_bits')==1 and ua.get('uart_parity_mode')=='none' and ua.get('uart_rx_gpio')==18 and ua.get('uart_tx_gpio')==17)
    net_ok=bool((st_data.get('network') or {}).get('sta_connected') is True and (st_data.get('network') or {}).get('sta_has_ip') is True)
    attrs_ok=bool(stg==200 and attrs==[])
    ok=bool(id_ok and route_ok and mq_ok and uart_ok and rt_ok and net_ok and attrs_ok)
    raw={'ts':now_iso(),'info':info,'status':st,'config':cfg_data,'uart_runtime':rt,'shared_attrs':attrs,'tb_shared_http':stg,'port_probe':'/dev/ttyUSB0','ok':ok}
    bp=ROOT/'state/baseline.json'; bp.write_text(json.dumps(raw,ensure_ascii=False,indent=1)); os.chmod(bp,0o600)
    rec={'event':'preflash_baseline','device_info':mask_deep(info),'identity_old_ok':id_ok,'routes':dp,'routes_ok':route_ok,'uart':ua,'uart_runtime':{k:rt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},'uart_frame_ok':frame_ok,'uart_runtime_ok':rt_ok,'mqtt':mask_deep(mq),'mqtt_connected':(st_data.get('mqtt') or {}).get('connected'),'mqtt_ok':mq_ok,'network_selected':{k:(st_data.get('network') or {}).get(k) for k in ('sta_connected','sta_has_ip','cfg_state','mqtt_connected')},'network_baseline_config_keys':{k:net.get(k) for k in ('net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2')},'network_ok':net_ok,'shared_attrs_http':stg,'shared_attrs':attrs,'shared_attrs_empty':attrs_ok,'uptime_ms':st_data.get('uptime_ms'),'reset_reason':st_data.get('reset_reason'),'ble_mtu':(st_data.get('ble') or {}).get('mtu'),'ok':ok}
    # mask network baseline keys (contains sensitive static/ssid? mask_net knows)
    rec['network_baseline_config_keys']=mask_deep(rec['network_baseline_config_keys'])
    EV.add(**rec)
    print(json.dumps({'ok':ok,'identity_old_ok':id_ok,'routes_ok':route_ok,'uart_ok':uart_ok,'uart_runtime_ok':rt_ok,'mqtt_ok':mq_ok,'net_ok':net_ok,'attrs_ok':attrs_ok,'uptime_ms':st_data.get('uptime_ms'),'reset_reason':st_data.get('reset_reason'),'build_sha':d.get('build_sha'),'firmware':d.get('firmware')},ensure_ascii=False),flush=True)
    await c.close(); return ok
ok=asyncio.run(main()); sys.exit(0 if ok else 2)
