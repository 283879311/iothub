import asyncio,json,os,sys,time
from pathlib import Path
sys.path.insert(0,'/tmp/dp07c-diag-20261220/tools/dp05_acceptance')
from r2lib import *
EV=Evidence('/tmp/dp07c-diag-20261220/evidence/A_pre.jsonl',reset=True)
STATE=Path('/tmp/dp07c-diag-20261220/state'); STATE.mkdir(mode=0o700,parents=True,exist_ok=True)
def mask_net(o):
 if isinstance(o,dict):
  out={}
  for k,v in o.items():
   lk=str(k).lower()
   if lk in ('sta_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','mqtt_host','sta_password','bssid','connected_ssid','client_id','mac','password','token','mqtt_token'):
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
 cfg=await c.v1('config.get',{'domains':['datapipe','uart','mqtt','network','bluetooth']},timeout=20)
 rt=await c.v1('uart.runtime',{},timeout=15)
 stg,attrs=tb_request('GET', f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/values/attributes/SHARED_SCOPE")
 rec={'device_info':mask(info),'status':{k:(st.get('data') or {}).get(k) for k in ('uptime_ms','reset_reason','partition')},'config':mask_net(cfg.get('data') or {}),'uart_runtime':mask(rt),'shared_attrs':attrs}
 EV.add(event='pre_flash_baseline',**rec)
 raw={'ts':now_iso(),'info':info,'status':st,'config':cfg.get('data') or {},'uart_runtime':rt,'shared_attrs':attrs}
 p=STATE/'baseline.json'; p.write_text(json.dumps(raw,ensure_ascii=False)); os.chmod(p,0o600)
 d=cfg.get('data') or {}; dp=d.get('datapipe') or {}; ua=d.get('uart') or {}; mq=d.get('mqtt') or {}
 print('INFO',json.dumps(mask(info),ensure_ascii=False))
 print('ROUTES',dp.get('saved'),'UART',{k:ua.get(k) for k in ('uart_baudrate','uart_data_bits','uart_stop_bits','uart_parity_mode','uart_rx_gpio','uart_tx_gpio')},'MQTT',mask(mq),'SHARED',attrs,'TB_HTTP',stg)
 await c.close()
asyncio.run(main())
