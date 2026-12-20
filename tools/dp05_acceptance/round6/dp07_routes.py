import asyncio, json, os, sys, time, re, base64
from pathlib import Path
sys.path.insert(0, '/tmp/dp07-r6/tools/dp05_acceptance')
from r2lib import *
EV=Evidence('/tmp/dp07-r6/evidence/A05_route_immediate.jsonl', reset=True)
SER='/tmp/dp07-r6/evidence/serial_dp07.log'
EXPECT_SHA='7c370682c'; EXPECT_DEV='IotHub-C8E4'

def mask_net(o):
    if isinstance(o,dict):
        out={}
        for k,v in o.items():
            lk=str(k).lower()
            if lk in ('sta_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','mqtt_host','sta_password'):
                out[k]='<redacted>' if isinstance(v,str) and v else v
            elif any(x in lk for x in ('token','password','passwd','secret')) and isinstance(v,(str,int)) and not isinstance(v,bool) and v:
                out[k]='<redacted>'
            else: out[k]=mask_net(v)
        return out
    if isinstance(o,list): return [mask_net(x) for x in o]
    return o

def serial_mark():
    try: return os.path.getsize(SER)
    except Exception: return 0
def serial_boot_count():
    try: return open(SER,'rb').read().decode('utf-8','replace').count('app_init: App version:')
    except Exception: return 0
def serial_new_responses(mark, wait=0.4):
    time.sleep(wait)
    try: data=open(SER,'rb').read()[mark:].decode('utf-8','replace')
    except Exception: return []
    out=[]
    for line in data.splitlines():
        m=re.search(r'rpc resp -> (\S+): (\{.*)$', line)
        if m:
            out.append({'topic':m.group(1),'suffix':m.group(1).rsplit('/',1)[-1] if m.group(1).startswith('v1/devices/me/rpc/response/') else None,'raw':m.group(2)})
    return out
def find_serial_resp(mark, want_id, wait=0.4):
    pat=json.dumps(want_id, ensure_ascii=False, separators=(',',':'))
    for sr in reversed(serial_new_responses(mark, wait)):
        if f'"id":{pat}' in (sr.get('raw') or ''):
            return sr
    return None

def tb_twoway(payload, timeout=20):
    uuid=env('IOTHUB_TB_DEVICE_UUID', required=True)
    t0=time.time()
    st,b=http_json('POST', tb_base()+f'/api/rpc/twoway/{uuid}', body=payload,
                   headers={**tb_headers(),'Content-Type':'application/json'}, timeout=timeout)
    return st,b,round((time.time()-t0)*1000,1)

def set_shared_data(payload):
    val=base64.b64encode(payload).decode()
    return tb_request('POST', f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/attributes/SHARED_SCOPE", body={'data':val})
def delete_shared_keys(keys):
    return tb_request('DELETE', f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/SHARED_SCOPE?keys={keys}")
def get_shared_attrs():
    return tb_request('GET', f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/values/attributes/SHARED_SCOPE")

async def tf_config_set(c, payload, ev_label):
    time.sleep(0.25)
    mark=serial_mark(); boot0=serial_boot_count()
    st,body,ms=tb_twoway(payload,timeout=20)
    sresp=find_serial_resp(mark, payload['params']['id'], wait=0.5)
    id_ok=isinstance(body,dict) and body.get('id')==payload['params']['id'] and type(body.get('id')) is type(payload['params']['id'])
    ok=isinstance(body,dict) and body.get('ok') is True and id_ok
    d=body.get('data') if isinstance(body,dict) else None
    rec={'event':ev_label,'request':mask(payload),'http_status':st,'elapsed_ms':ms,
         'response':mask_net(body) if isinstance(body,dict) else str(body)[:400],
         'id_ok':id_ok,'http_ok':ok,
         'serial_response':{'topic':sresp.get('topic') if sresp else None,'suffix':sresp.get('suffix') if sresp else None,'raw':(sresp.get('raw')[:220] if sresp else None)},
         'serial_topic_ok':bool(sresp and sresp.get('suffix') and f'"id":{json.dumps(payload["params"]["id"],separators=(",",":"))}' in sresp.get('raw',''))}
    EV.add(**rec)
    print(ev_label,'http',st,'ok',ok,'id_ok',id_ok,'suffix',rec['serial_response']['suffix'],'ms',ms)
    return st,body,rec

async def read_datapipe(c):
    r=await c.v1('config.get',{'domains':['datapipe']},timeout=15)
    if not r.get('ok'): raise RuntimeError(f'BLE config.get datapipe failed: {mask(r)}')
    return r['data']['datapipe']

async def main():
    c=await open_session()
    info=await c.v1('device.info',{},timeout=10)
    idok=bool(info.get('ok') and (info.get('data') or {}).get('build_sha')==EXPECT_SHA and (info.get('data') or {}).get('device_id')==EXPECT_DEV)
    if not idok:
        await c.close(); raise RuntimeError(f'identity mismatch: {mask(info)}')
    st0=await c.v1('device.status',{},timeout=15)
    up0=(st0.get('data') or {}).get('uptime_ms'); reset0=(st0.get('data') or {}).get('reset_reason')
    dp0=await read_datapipe(c)
    EV.add(event='start_state', device_info=mask(info), uptime_ms=up0, reset_reason=reset0, datapipe=dp0)
    assert dp0['saved']=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}, f'unexpected starting routes {dp0}'

    # 1) route config.set via TB wrapper, numeric id 72
    payload={"method":"config.set","params":{"id":72,"version":"1.0","cmd":"config.set","args":{"patch":{"data_route_uart1":2,"data_route_ble":1,"data_route_mqtt":2}}}}
    st,body,rec=await tf_config_set(c,payload,'route_set_2_1_2')
    setok=bool(st==200 and rec['http_ok'] and rec['serial_topic_ok'] and isinstance(body.get('data'),dict) and body['data'].get('success') is True and body['data'].get('effect')=='none')
    # readback BLE
    dp=await read_datapipe(c)
    routes_ok=bool(dp.get('saved')=={'data_route_uart1':2,'data_route_ble':1,'data_route_mqtt':2} and dp.get('effective')==dp.get('saved') and dp.get('loopback') is False and dp.get('mqtt_exclusive') is False)
    # readback via TB wrapper
    time.sleep(0.25); mark=serial_mark(); q={"method":"config.get","params":{"id":"dp07-route-read","version":"1.0","cmd":"config.get","args":{"domains":["datapipe"]}}}
    stq,bq,msq=tb_twoway(q); srq=find_serial_resp(mark,'dp07-route-read',0.5)
    bdp=((bq or {}).get('data') or {}).get('datapipe') if isinstance(bq,dict) else None
    tb_read_ok=bool(stq==200 and isinstance(bq,dict) and bq.get('id')=='dp07-route-read' and bq.get('ok') is True and bdp==dp and srq and srq.get('suffix'))
    EV.add(event='route_readback', datapipe_ble=dp, datapipe_tb=bdp, tb_read_http=stq, tb_read_ok=tb_read_ok,
           tb_read_suffix=srq.get('suffix') if srq else None, set_ok=setok, routes_ok=routes_ok)
    print('route set_ok',setok,'routes_ok',routes_ok,'datapipe',dp,'tb_read_ok',tb_read_ok)
    if not (setok and routes_ok and tb_read_ok):
        await c.close(); raise RuntimeError('route set/readback failed')

    uart=Uart(env_uart_port()); uart.configure(115200,8,'none',1)
    def data_notifs_since(lm):
        items=c.data_log_since(lm)
        return b''.join(x['data'] for x in items), items
    try:
        # 2a) UART1 -> BLE exact
        p=make_payload(64,'DP07|R124|U2B|',seed='dp07-r124-u2b')
        c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input)
        await asyncio.to_thread(uart.write,p)
        got=await c.wait_data(len(p),timeout=3.0,settle=0.12)
        await asyncio.sleep(0.15); got += c.take_data()
        await asyncio.sleep(0.1); extra_u=await asyncio.to_thread(uart.read_for,0.15)
        concat,items=data_notifs_since(lm)
        ok=bool(got==p and concat==p and len(extra_u)==0)
        EV.add(event='byte_u2b',ok=ok,sent_len=len(p),sent_sha256=sha256(p),got_len=len(got),got_sha256=sha256(got),
               notification_count=len(items),notification_lens=[x['len'] for x in items],extra_uart=len(extra_u),
               first_diff=next((i for i,(a,b) in enumerate(zip(p,got)) if a!=b), None if len(p)==len(got) else min(len(p),len(got))))
        print('U2B',ok,'len',len(got),'notifs',len(items),'extra_u',len(extra_u))
        if not ok: raise RuntimeError('U2B byte test failed')

        # 2b) BLE -> UART1 exact (unselected BLE notify must be silent)
        p2=make_payload(64,'DP07|R124|B2U|',seed='dp07-r124-b2u')
        await asyncio.to_thread(uart.flush_input); c.clear_data(); lm=c.data_log_mark()
        await c.data_write(p2,chunk=64,response=True)
        got2=await asyncio.to_thread(uart.read_exact,len(p2),3.0,0.05)
        await asyncio.sleep(0.15); extra_u2=await asyncio.to_thread(uart.read_for,0.15)
        await asyncio.sleep(0.1); extra_b2=c.take_data()
        concat2,_=data_notifs_since(lm)
        ok2=bool(got2==p2 and len(extra_u2)==0 and len(extra_b2)==0 and len(concat2)==0)
        EV.add(event='byte_b2u',ok=ok2,sent_len=len(p2),sent_sha256=sha256(p2),got_len=len(got2),got_sha256=sha256(got2),
               extra_uart=len(extra_u2),extra_ble=len(extra_b2),
               first_diff=next((i for i,(a,b) in enumerate(zip(p2,got2)) if a!=b), None if len(p2)==len(got2) else min(len(p2),len(got2))))
        print('B2U',ok2,'len',len(got2),'extra_u',len(extra_u2),'extra_b',len(extra_b2))
        if not ok2: raise RuntimeError('B2U byte test failed')

        # 2c) MQTT -> BLE via TB shared attr data (unselected UART silent)
        p3=make_payload(96,'DP07|R124|M2B|',seed='dp07-r124-m2b')
        c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input)
        st3,b3=set_shared_data(p3)
        got3=await c.wait_data(len(p3),timeout=4.0,settle=0.12)
        await asyncio.sleep(0.15); got3 += c.take_data()
        extra_u3=await asyncio.to_thread(uart.read_for,0.15)
        concat3,items3=data_notifs_since(lm)
        ok3=bool(st3==200 and got3==p3 and concat3==p3 and len(extra_u3)==0)
        EV.add(event='byte_m2b',ok=ok3,http_status=st3,api_response=str(b3)[:200],
               sent_len=len(p3),sent_sha256=sha256(p3),got_len=len(got3),got_sha256=sha256(got3),
               notification_count=len(items3),notification_lens=[x['len'] for x in items3],extra_uart=len(extra_u3),
               first_diff=next((i for i,(a,b) in enumerate(zip(p3,got3)) if a!=b), None if len(p3)==len(got3) else min(len(p3),len(got3))))
        print('M2B',ok3,'len',len(got3),'notifs',len(items3),'extra_u',len(extra_u3),'http',st3)
        if not ok3: raise RuntimeError('M2B byte test failed')

        # cleanup shared attr data and verify empty
        std,bd=delete_shared_keys('data')
        await asyncio.sleep(0.3)
        # no extra bytes should appear from deletion
        extra_del=c.take_data(); extra_u_del=await asyncio.to_thread(uart.read_for,0.15)
        stg,attrs=get_shared_attrs()
        EV.add(event='shared_attr_cleanup',delete_status=std,get_status=stg,shared_attrs=attrs,
               extra_ble_after_delete=len(extra_del),extra_uart_after_delete=len(extra_u_del),
               ok=bool(std in (200,204) and stg==200 and attrs==[] and len(extra_del)==0 and len(extra_u_del)==0))
        print('cleanup shared',std,stg,attrs,'extra',len(extra_del),len(extra_u_del))
        if not (std in (200,204) and stg==200 and attrs==[] and len(extra_del)==0 and len(extra_u_del)==0):
            raise RuntimeError('shared attr cleanup failed')

        # restore original routes via TB wrapper, string id
        payloadr={"method":"config.set","params":{"id":"dp07-route-restore","version":"1.0","cmd":"config.set","args":{"patch":{"data_route_uart1":2,"data_route_ble":5,"data_route_mqtt":2}}}}
        str_,bodyr,recr=await tf_config_set(c,payloadr,'route_restore_2_5_2')
        dpr=await read_datapipe(c)
        restore_ok=bool(str_==200 and recr['http_ok'] and recr['serial_topic_ok'] and dpr.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}
                        and dpr.get('effective')==dpr.get('saved') and dpr.get('loopback') is False and dpr.get('mqtt_exclusive') is False)
        EV.add(event='route_restore_readback',datapipe=dpr,restore_ok=restore_ok,response=mask_net(bodyr))
        print('restore',restore_ok,dpr)
        if not restore_ok: raise RuntimeError('route restore failed')
    finally:
        uart.close()

    # no reboot check
    await asyncio.sleep(2.5)
    st1=await c.v1('device.status',{},timeout=15)
    up1=(st1.get('data') or {}).get('uptime_ms'); reset1=(st1.get('data') or {}).get('reset_reason')
    boots=serial_boot_count()
    no_reboot=bool(c.cli.is_connected and up0 is not None and up1 is not None and up1>up0 and reset0==reset1)
    EV.add(event='route_summary',overall_ok=True,no_reboot=no_reboot,uptime_before=up0,uptime_after=up1,
           reset_before=reset0,reset_after=reset1,serial_boot_count=boots,connected=c.cli.is_connected)
    print('SUMMARY no_reboot',no_reboot,'uptime',up0,'->',up1,'reset',reset0,reset1,'boots',boots)
    await c.close()

asyncio.run(main())
