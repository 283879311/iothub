import asyncio,sys,json,time
sys.path.insert(0,'/tmp/dp06b-r5')
from r3lib import *
def masknet(o):
    if isinstance(o,dict):
        out={}
        for k,v in o.items():
            lk=str(k).lower()
            if lk in ('sta_ssid','connected_ssid','sta_ip','bssid','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','mqtt_host','sta_password','client_id','bt_device_name','persistent_static_ip'):
                out[k]='<redacted>'
            else: out[k]=masknet(v)
        return out
    if isinstance(o,list): return [masknet(x) for x in o]
    return o
async def main():
    c=await open_session()
    info=await c.v1('device.info',{},timeout=10,token=False)
    st=await c.v1('device.status',{},timeout=10)
    cfg=await c.v1('config.get',{'domains':['mqtt','uart','datapipe','network','bluetooth']},timeout=20)
    rt=await get_uart_runtime(c)
    rec={'event':'A03_r5','ts':time.strftime('%Y-%m-%dT%H:%M:%S%z'),'device_info':mask(info),
         'uptime_ms':(st['data'] or {}).get('uptime_ms'),'reset_reason':(st['data'] or {}).get('reset_reason'),'partition':(st['data'] or {}).get('partition'),
         'mqtt':(st['data'] or {}).get('mqtt'),'network':{k:(st['data'].get('network') or {}).get(k) for k in ('sta_connected','sta_has_ip','cfg_state','mqtt_connected','internet_verified')},
         'ble':(st['data'] or {}).get('ble'),'heap':(st['data'] or {}).get('heap'),'config':masknet(cfg),
         'uart_runtime':{k:rt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')}}
    ev=Evidence('/tmp/dp06b-r5/evidence/A03/status_after_boot.jsonl',reset=True); ev.add(**rec)
    print(json.dumps({'info':mask(info)['data'],'uptime':rec['uptime_ms'],'mqtt':rec['mqtt'],'network':rec['network'],'dp':rec['config']['data']['datapipe'],'uart':rec['config']['data']['uart'],'mqtt_cfg':{k:rec['config']['data']['mqtt'].get(k) for k in ('mqtt_backend','mqtt_port','mqtt_use_tls','mqtt_token_set','connected')},'ble':rec['ble']},ensure_ascii=False))
    await c.close()
asyncio.run(main())
