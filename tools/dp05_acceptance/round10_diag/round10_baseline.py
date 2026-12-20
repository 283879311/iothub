import asyncio,json,os,sys,time,urllib.request
from pathlib import Path
sys.path.insert(0,'/tmp/dp07c-diag-20261220/tools/dp05_acceptance')
from r2lib import *
EV=Evidence('/tmp/dp07c-diag-20261220/evidence/A_baseline_round10.jsonl',reset=True)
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
 c=await open_session(); info=await c.v1('device.info',{},timeout=10)
 st=await c.v1('device.status',{},timeout=15)
 cfg=await c.v1('config.get',{'domains':['datapipe','uart','mqtt','network']},timeout=20)
 rt=await get_uart_runtime(c)
 d=cfg.get('data') or {}; net=d.get('network') or {}
 uuid=env('IOTHUB_TB_DEVICE_UUID'); stg,attrs=tb_request('GET', f'/api/plugins/telemetry/DEVICE/{uuid}/values/attributes/SHARED_SCOPE')
 stdev,dev=tb_request('GET',f'/api/device/{uuid}')
 age=None; tsstatus=None
 try:
  req=urllib.request.Request(tb_base()+f'/api/plugins/telemetry/DEVICE/{uuid}/values/timeseries',headers={'X-Authorization':'ApiKey '+env('IOTHUB_TB_API_KEY',required=True),'Accept':'application/json'})
  with urllib.request.urlopen(req,timeout=8) as r: tsstatus=r.status; data=json.load(r)
  ts=max(int(v.get('ts',0)) for vals in data.values() if isinstance(vals,list) for v in vals if isinstance(v,dict)); age=round((time.time()*1000-ts)/1000,1)
 except Exception: pass
 rec={'event':'baseline_round10','device_info':mask(info),'status_summary':{
   'uptime_ms':(st.get('data') or {}).get('uptime_ms'),'reset_reason':(st.get('data') or {}).get('reset_reason'),'partition':(st.get('data') or {}).get('partition'),
   'mqtt':(st.get('data') or {}).get('mqtt'),'network_selected':{k:((st.get('data') or {}).get('network') or {}).get(k) for k in ('sta_connected','sta_has_ip','cfg_state','mqtt_connected')},
   'ble':(st.get('data') or {}).get('ble'),'stack':(st.get('data') or {}).get('stack')},
   'config':{'datapipe':d.get('datapipe'),'uart':d.get('uart'),'mqtt':mask_net(d.get('mqtt') or {}),
             'network_selected':{k:net.get(k) for k in ('net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2')}},
   'uart_runtime':{k:rt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},
   'tb_instance':{'device_http':stdev,'device_uuid':uuid,'device_name':(dev or {}).get('name') if isinstance(dev,dict) else None,'type':(dev or {}).get('type') if isinstance(dev,dict) else None,'shared_attrs_http':stg,'shared_attrs':attrs,'data_attr_present':any(isinstance(a,dict) and a.get('key')=='data' for a in (attrs or [])),'telemetry_age_s':age,'telemetry_http':tsstatus},
   'ok':bool((info.get('data') or {}).get('build_sha')=='9a7f2504c' and d.get('datapipe',{}).get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and d.get('uart',{}).get('uart_baudrate')==115200 and attrs==[])}
 EV.add(**rec)
 print(json.dumps({'ok':rec['ok'],'info':mask(info),'routes':d.get('datapipe'),'uart':d.get('uart'),'net_selected':rec['config']['network_selected'],'tb':rec['tb_instance'],'ble':rec['status_summary']['ble'],'stack':rec['status_summary']['stack']},ensure_ascii=False,indent=1)[:4000])
 await c.close()
asyncio.run(main())
