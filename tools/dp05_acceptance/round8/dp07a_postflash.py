import asyncio,json,sys
sys.path.insert(0,'/tmp/dp07a-r2-20261220/tools/dp05_acceptance')
from r2lib import *
EV=Evidence('/tmp/dp07a-r2-20261220/evidence/A_post_flash.jsonl',reset=True)
def mask_net(o):
 if isinstance(o,dict):
  out={}
  for k,v in o.items():
   lk=str(k).lower()
   if lk in ('sta_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','mqtt_host','sta_password','bssid','connected_ssid','client_id','mac') or any(x in lk for x in ('token','password','secret')):
    out[k]='<redacted>' if isinstance(v,str) and v else v
   else: out[k]=mask_net(v)
  return out
 if isinstance(o,list): return [mask_net(x) for x in o]
 return o
async def main():
 c=await open_session()
 info=await c.v1('device.info',{},timeout=10)
 st=await c.v1('device.status',{},timeout=15)
 cfg=await c.v1('config.get',{'domains':['datapipe','uart','mqtt','network']},timeout=20)
 rt=await get_uart_runtime(c)
 d=cfg.get('data') or {}; dp=d.get('datapipe') or {}; ua=d.get('uart') or {}; mq=d.get('mqtt') or {}
 stg,attrs=tb_request('GET', f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/values/attributes/SHARED_SCOPE")
 frame,reason=uart_matches_saved_active(ua,rt.get('active'),115200,8,'none',1,'8N1')
 id_ok=bool(info.get('ok') and (info.get('data') or {}).get('build_sha')=='d6e3ffbab' and (info.get('data') or {}).get('firmware')=='1.3-83c1291c-dirty' and (info.get('data') or {}).get('device_id')=='IotHub-C8E4')
 cfg_ok=bool(dp.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp.get('effective')==dp.get('saved') and dp.get('loopback') is False
              and ua.get('uart_baudrate')==115200 and ua.get('uart_data_bits')==8 and ua.get('uart_stop_bits')==1 and ua.get('uart_parity_mode')=='none')
 mq_ok=bool(mq.get('mqtt_backend')=='tb_selfhost' and mq.get('mqtt_port')==21883 and mq.get('mqtt_use_tls') is False and mq.get('mqtt_token_set') is True and mq.get('connected') is True)
 rt_ok=bool(rt.get('runtime_available') and rt.get('driver_installed') and frame and rt.get('last_apply_error')=='')
 rec={'event':'post_flash','device_info':mask(info),'id_ok':id_ok,'status':{k:(st.get('data') or {}).get(k) for k in ('uptime_ms','reset_reason','partition')},
      'datapipe':dp,'uart':ua,'uart_runtime':{k:rt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},
      'mqtt':mask_net(mq),'mqtt_connected':(st.get('data') or {}).get('mqtt'),'shared_attrs_status':stg,'shared_attrs':attrs,
      'cfg_ok':cfg_ok,'mq_ok':mq_ok,'rt_ok':rt_ok,'overall_ok':bool(id_ok and cfg_ok and mq_ok and rt_ok and attrs==[] and (st.get('data') or {}).get('mqtt',{}).get('connected') is True)}
 EV.add(**rec)
 print(json.dumps({'id_ok':id_ok,'cfg_ok':cfg_ok,'mq_ok':mq_ok,'rt_ok':rt_ok,'overall_ok':rec['overall_ok'],'device':(info.get('data') or {}).get('device_id'),'fw':(info.get('data') or {}).get('firmware'),'sha':(info.get('data') or {}).get('build_sha')},ensure_ascii=False))
 await c.close()
asyncio.run(main())
