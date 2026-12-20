import asyncio,json,sys,time,urllib.request,os
from pathlib import Path
sys.path.insert(0,'/tmp/dp07a-r2-20261220')
from dp07a_lib import *
EV=Evidence('/tmp/dp07a-r2-20261220/evidence/A_final_state.jsonl',reset=True)
BASE=json.loads(Path('/tmp/dp07a-r2-20261220/state/baseline.json').read_text())
async def main():
 c=await open_session(); info=await c.v1('device.info',{},timeout=10)
 st0=await c.v1('device.status',{},timeout=15); d0=st0.get('data') or {}; up0=d0.get('uptime_ms'); reset0=d0.get('reset_reason')
 cfg0=await c.v1('config.get',{'domains':['mqtt','uart','datapipe','network']},timeout=20); dc0=cfg0.get('data') or {}
 EV.add(event='pre_final_restore',device_info=mask(info),uptime_ms=up0,reset_reason=reset0,mqtt=mask_net(dc0.get('mqtt') or {}),uart=dc0.get('uart'),datapipe=dc0.get('datapipe'))
 # restore routes 2/5/2 if needed
 dp=dc0.get('datapipe') or {}
 if dp.get('saved')!={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}:
  r=await c.v1('config.set',{'patch':{'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}},timeout=20)
  EV.add(event='restore_routes',response=mask(r),ok=bool(r.get('ok')))
 await asyncio.sleep(0.3)
 # restore TB backend if not already
 mq=dc0.get('mqtt') or {}
 if not (mq.get('mqtt_backend')=='tb_selfhost' and mq.get('mqtt_port')==21883 and mq.get('mqtt_token_set') is True):
  rt=await restore_tb(c); EV.add(event='restore_tb',**rt)
 await asyncio.sleep(0.5)
 # final readback
 info2=await c.v1('device.info',{},timeout=10)
 st1=await c.v1('device.status',{},timeout=15); d1=st1.get('data') or {}
 cfg1=await c.v1('config.get',{'domains':['mqtt','uart','datapipe','network']},timeout=20); dc1=cfg1.get('data') or {}
 rt1=await get_uart_runtime(c)
 mq1=dc1.get('mqtt') or {}; ua1=dc1.get('uart') or {}; dp1=dc1.get('datapipe') or {}; net1=dc1.get('network') or {}
 b=BASE['config']; b_mq=b.get('mqtt') or {}; b_ua=b.get('uart') or {}; b_net=b.get('network') or {}
 mq_keys=('mqtt_backend','mqtt_host','mqtt_port','mqtt_use_tls','mqtt_token_set')
 mq_match=all(mq1.get(k)==b_mq.get(k) for k in mq_keys)
 uart_match=(ua1==b_ua)
 net_keys=['net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2']
 net_match=all(net1.get(k)==b_net.get(k) for k in net_keys)
 routes_ok=bool(dp1.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp1.get('effective')==dp1.get('saved') and dp1.get('loopback') is False)
 frame_ok,reason=uart_matches_saved_active(ua1,rt1.get('active'),115200,8,'none',1,'8N1')
 rt_ok=bool(rt1.get('runtime_available') and rt1.get('driver_installed') and frame_ok and rt1.get('last_apply_error')=='')
 id_ok=bool(info2.get('ok') and (info2.get('data') or {}).get('device_id')==EXPECT_DEV and (info2.get('data') or {}).get('build_sha')==EXPECT_SHA and (info2.get('data') or {}).get('firmware')==EXPECT_VER)
 stg,attrs=tb_request('GET', f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/values/attributes/SHARED_SCOPE")
 shared_ok=bool(stg==200 and attrs==[])
 tb_age=None; tb_status=None
 try:
  req=urllib.request.Request(tb_base()+f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/values/timeseries",headers={'X-Authorization':'ApiKey '+env('IOTHUB_TB_API_KEY',required=True),'Accept':'application/json'})
  with urllib.request.urlopen(req,timeout=8) as r: tb_status=r.status; data=json.load(r)
  ts=max(int(v.get('ts',0)) for vals in data.values() if isinstance(vals,list) for v in vals if isinstance(v,dict))
  tb_age=round((time.time()*1000-ts)/1000,1)
 except Exception: pass
 up1=d1.get('uptime_ms')
 no_reboot=bool(c.cli.is_connected and up0 is not None and up1 is not None and up1>up0 and d1.get('reset_reason')==reset0)
 mqtt_conn=((d1.get('mqtt') or {}).get('connected') is True)
 rec={'event':'final_state','device_info':mask(info2),'id_ok':id_ok,'uptime_before':up0,'uptime_after':up1,'reset_reason':d1.get('reset_reason'),
      'mqtt':mask_net(mq1),'mqtt_ok':bool(mq_match and mqtt_conn),'uart':ua1,'uart_ok':uart_match,'uart_runtime':{k:rt1.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},
      'uart_runtime_ok':rt_ok,'uart_frame_reason':reason,'datapipe':dp1,'routes_ok':routes_ok,'network_match_baseline':net_match,
      'network_selected':{k:net1.get(k) for k in ('net_mode','sta_use_static')},'shared_attrs_status':stg,'shared_attrs':attrs,'shared_attrs_empty':shared_ok,
      'tb_device_http':(tb_request('GET',f"/api/device/{env('IOTHUB_TB_DEVICE_UUID')}")[0]),'tb_latest_age_s':tb_age,'tb_http_status':tb_status,'no_reboot':no_reboot,
      'overall_ok':bool(id_ok and mq_match and mqtt_conn and uart_match and rt_ok and routes_ok and net_match and shared_ok and no_reboot and tb_age is not None and tb_age<120),'connected':c.cli.is_connected}
 EV.add(**rec)
 print(json.dumps({k:rec[k] for k in ('id_ok','mqtt_ok','uart_ok','uart_runtime_ok','routes_ok','network_match_baseline','shared_attrs_empty','no_reboot','tb_latest_age_s','overall_ok')},ensure_ascii=False))
 await c.close()
asyncio.run(main())
