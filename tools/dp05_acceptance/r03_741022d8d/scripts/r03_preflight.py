import asyncio, json, os, re, sys, time
from pathlib import Path
ROOT=Path('/tmp/dp-r03-device-20261221')
sys.path.insert(0, str(ROOT/'scripts/lib'))
from r2lib import *

EVCTL=Evidence(str(ROOT/'evidence/r03_control.jsonl'), reset=True)

def mask_net(o):
    if isinstance(o,dict):
        out={}
        for k,v in o.items():
            lk=str(k).lower()
            if lk in ('sta_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','mqtt_host','sta_password','bssid','connected_ssid','client_id','mac','password','token','mqtt_token','address','bt_device_name'):
                out[k]='<redacted>' if isinstance(v,str) and v else v
            elif any(x in lk for x in ('token','password','passwd','secret')) and isinstance(v,(str,int)) and not isinstance(v,bool) and v:
                out[k]='<redacted>'
            else: out[k]=mask_net(v)
        return out
    if isinstance(o,list): return [mask_net(x) for x in o]
    return o

def set_private(key, val):
    p=ROOT/'private/env.sh'; s=p.read_text() if p.exists() else ''
    line=f"export {key}='{val}'"
    if re.search(rf"^export {key}='[^']*'$", s, re.M):
        s=re.sub(rf"^export {key}='[^']*'$", line, s, flags=re.M)
    else:
        s+=('\n' if s and not s.endswith('\n') else '')+line+'\n'
    p.write_text(s); os.chmod(p,0o600)

async def main():
    info=None; c=None; pc=None
    try:
        c=await BleClient.connect(timeout=15, address=env('IOTHUB_BLE_ADDR'))
        await c.login()
        info=await c.v1('device.info',{},timeout=10)
        d=info.get('data') or {}
        id_ok=bool(info.get('ok') and d.get('device_id')=='IotHub-C8E4' and d.get('build_sha')=='741022d8d' and d.get('firmware')=='1.3-24485527-dirty')
        if not id_ok: raise RuntimeError(f'identity mismatch: {mask_net(info)}')
        st=await c.v1('device.status',{},timeout=15)
        cfg=await c.v1('config.get',{'domains':['datapipe','uart','mqtt','network']},timeout=20)
        rt=await c.v1('uart.runtime',{},timeout=15)
        dc=cfg.get('data') or {}
        dp=dc.get('datapipe') or {}; ua=dc.get('uart') or {}; mq=dc.get('mqtt') or {}; net=dc.get('network') or {}
        sdc=st.get('data') or {}
        base_routes=(dp.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp.get('effective')==dp.get('saved') and dp.get('loopback') is False and dp.get('mqtt_exclusive') is False)
        uart_ok=bool(ua.get('uart_baudrate')==115200 and ua.get('uart_data_bits')==8 and ua.get('uart_stop_bits')==1 and str(ua.get('uart_parity')).lower() in ('0','none') and (rt.get('data') or {}).get('baudrate')==115200 and (rt.get('data') or {}).get('frame')=='8N1')
        # TB API/credential preflight
        uuid=env('IOTHUB_TB_DEVICE_UUID',required=True)
        st_dev,dev=tb_request('GET', f'/api/device/{uuid}')
        st_cred,cred=tb_request('GET', f'/api/device/{uuid}/credentials')
        token=cred.get('credentialsId') if isinstance(cred,dict) else None
        tb_cred_ok=bool(st_cred==200 and isinstance(cred,dict) and cred.get('credentialsType')=='ACCESS_TOKEN' and token)
        if tb_cred_ok: set_private('IOTHUB_TB_TOKEN', token)
        st_attr,attrs=tb_request('GET', f'/api/plugins/telemetry/DEVICE/{uuid}/values/attributes/SHARED_SCOPE')
        attrs_ok=bool(st_attr==200 and attrs==[])
        mq_ok=bool(mq.get('mqtt_backend')=='tb_selfhost' and mq.get('mqtt_port')==21883 and mq.get('mqtt_token_set') is True and (sdc.get('mqtt') or {}).get('connected') is True)
        # custom broker preflight: connect, subscribe UP, ensure no residual
        pc=DiagMqttPc(env('IOTHUB_CUSTOM_HOST',required=True), int(env('IOTHUB_CUSTOM_PORT','1883')), name='r03pre')
        pc.connect(8)
        sub=pc.subscribe(UP_TOPIC,1,5)
        await asyncio.sleep(0.5)
        up_msgs=[m for m in pc.snapshot() if m['topic']==UP_TOPIC]
        pc_ok=bool(sub and all(isinstance(x,int) and 0<=x<=2 for x in sub) and len(up_msgs)==0)
        pc.close(); pc=None
        ble=sdc.get('ble') or {}
        rec={
          'event':'preflight','identity_ok':id_ok,'device_info':mask_net(info),
          'uptime_ms':sdc.get('uptime_ms'),'reset_reason':sdc.get('reset_reason'),
          'ble':{'connected':ble.get('connected'),'mtu':ble.get('mtu'),'advertising':ble.get('advertising')},
          'routes':dp,'routes_ok':base_routes,
          'uart':ua,'uart_runtime':{k:(rt.get('data') or {}).get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},'uart_ok':uart_ok,
          'mqtt':mask_net(mq),'mqtt_status':mask_net(sdc.get('mqtt') or {}),'mqtt_ok':mq_ok,
          'network_selected':{k:net.get(k) for k in ('net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2')},
          'tb':{'device_http':st_dev,'device_name':(dev or {}).get('name') if isinstance(dev,dict) else None,'cred_http':st_cred,'cred_type':cred.get('credentialsType') if isinstance(cred,dict) else None,'attrs_http':st_attr,'attrs_count':len(attrs) if isinstance(attrs,list) else None,'attrs_ok':attrs_ok,'cred_ok':tb_cred_ok},
          'custom_broker':{'host':env('IOTHUB_CUSTOM_HOST',''),'port':int(env('IOTHUB_CUSTOM_PORT','1883')),'suback':sub,'pre_up_count':len(up_msgs),'ok':pc_ok},
        }
        rec['ok']=bool(id_ok and base_routes and uart_ok and mq_ok and attrs_ok and tb_cred_ok and pc_ok and ble.get('connected') is True)
        EVCTL.add(**rec)
        print(json.dumps({k:rec[k] for k in ('ok','identity_ok','routes_ok','uart_ok','mqtt_ok','ble','tb','custom_broker')},ensure_ascii=False,indent=1))
        return rec['ok']
    except Exception as e:
        EVCTL.add(event='preflight_exception',error=f'{type(e).__name__}: {e}',device_info=mask_net(info) if info else None)
        print('PREFLIGHT_EXCEPTION',type(e).__name__,str(e)[:300])
        return False
    finally:
        if pc is not None:
            try: pc.close()
            except Exception: pass
        if c is not None:
            try: await c.close()
            except Exception: pass

from r2lib import MqttPc
class DiagMqttPc(MqttPc):
    def __init__(self,*a,**kw):
        super().__init__(*a,**kw); self.raw_msgs=[]; self.mq_lock=__import__('threading').Lock()
    def _on_message(self,client,userdata,msg):
        import time as _t
        b=bytes(msg.payload)
        with self.mq_lock: self.raw_msgs.append({'t':_t.time(),'topic':msg.topic,'len':len(b),'data':b,'retain':bool(msg.retain)})
        super()._on_message(client,userdata,msg)
    def snapshot(self):
        with self.mq_lock: return list(self.raw_msgs)

ok=asyncio.run(main())
sys.exit(0 if ok else 2)
