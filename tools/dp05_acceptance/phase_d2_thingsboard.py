import asyncio, sys, json, time, os, base64
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from r2lib import *
EV=Evidence(evidence_path('phase_d2_tb.jsonl'), reset=True)

class Holder:
    def __init__(self,c): self.c=c; self.t0=time.time(); self.reconnects=0
    async def reconnect(self):
        try: await self.c.close()
        except Exception: pass
        self.c=await open_session(); self.t0=time.time(); self.reconnects+=1; return self.c
    async def maybe(self):
        if time.time()-self.t0>20.0: await self.reconnect()
        return self.c

async def set_tb_config(c, token):
    patch={'mqtt_backend':'tb_selfhost','mqtt_host':env('IOTHUB_TB_HOST'),'mqtt_port':int(env('IOTHUB_TB_PORT')),
           'mqtt_use_tls':False,'mqtt_token':token}
    r=await c.v1('config.set',{'patch':patch},timeout=20)
    return r

async def set_custom_config(c):
    patch={'mqtt_backend':'custom','mqtt_host':env('IOTHUB_CUSTOM_HOST'),'mqtt_port':int(env('IOTHUB_CUSTOM_PORT')),
           'mqtt_use_tls':False,'token_clear':True}
    return await c.v1('config.set',{'patch':patch},timeout=20)

async def wait_connected(holder, backend, port, timeout=18):
    deadline=time.time()+timeout; last=None
    while time.time()<deadline:
        c=await holder.maybe()
        st=await c.v1('device.status',{},timeout=10)
        cf=await c.v1('config.get',{'domains':['mqtt']},timeout=10)
        mq=(cf.get('data') or {}).get('mqtt') or {}
        md=(st.get('data') or {}).get('mqtt') or {}
        last=(mq,md,st)
        if mq.get('mqtt_backend')==backend and mq.get('mqtt_port')==port and md.get('connected'):
            return True, last
        await asyncio.sleep(0.4)
    return False, last

def tb_attr_base():
    return f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}"

def set_shared_data(payload):
    val=base64.b64encode(payload).decode()
    return tb_request('POST', tb_attr_base()+'/attributes/SHARED_SCOPE', body={'data':val})

def delete_shared_keys(keys):
    return tb_request('DELETE', tb_attr_base()+'/SHARED_SCOPE?keys='+keys)

async def read_uart_expect(uart, n, timeout=5.0):
    return await asyncio.to_thread(uart.read_exact, n, timeout, 0.05)

async def main():
    holder=Holder(await open_session())
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    # cleanup leftover probe attribute using correct endpoint
    stc,bodyc=delete_shared_keys('dp05_probe')
    EV.add(event='cleanup_probe_attr',status=stc)
    res={}
    # Ensure device is on custom (not subscribed to TB) before setting the historical shared attribute
    c=await holder.reconnect()
    r0=await set_custom_config(c)
    ok_c0,lastc0=await wait_connected(holder,'custom',int(env('IOTHUB_CUSTOM_PORT')),timeout=15)
    EV.add(event='start_switch_custom',ok=ok_c0,response=mask(r0))
    print('start custom',ok_c0)
    # ensure route MQTT->UART
    c=await holder.maybe()
    await set_routes(c,0,0,1,EV,'D02_route_mqtt_uart')
    # 1) historical shared attr set while device is on custom (not subscribed to TB)
    hist=make_payload(64,'TB|HISTORICAL|IGNORE|',seed='tbhist1')
    sh,body=set_shared_data(hist)
    EV.add(event='set_historical_attr',status=sh,payload_len=len(hist))
    print('set historical attr status',sh)
    # 2) switch device to ThingsBoard
    c=await holder.maybe()
    r=await set_tb_config(c, env('IOTHUB_TB_TOKEN'))
    EV.add(event='switch_tb',response=mask(r))
    print('switch TB response', json.dumps(mask(r),ensure_ascii=False)[:250])
    ok_conn,last=await wait_connected(holder,'tb_selfhost',int(env('IOTHUB_TB_PORT')),timeout=20)
    print('TB connected',ok_conn)
    EV.add(event='tb_connected',ok=ok_conn,config_mask=mask((last[0] if last else {})),status_mqtt=(last[1] if last else {}))
    uart.flush_input()
    await asyncio.sleep(4.0)
    historical_bytes=await asyncio.to_thread(uart.read_for, 0.2)
    hist_ok=(ok_conn and len(historical_bytes)==0)
    EV.add(event='historical_not_forwarded',bytes=len(historical_bytes),ok=hist_ok)
    print('historical ignored:',hist_ok,'bytes',len(historical_bytes))
    res['F08_historical_ignored']=hist_ok
    # 3) live shared data downlink sizes 128 and 600
    live_ok=True
    for size in (128,600):
        p=make_payload(size,f'TB|LIVE-DOWN|{size}|',seed=f'tbdown-{size}')
        st,b=set_shared_data(p)
        got=await read_uart_expect(uart,size,timeout=5.0)
        extra=uart.read_for(0.1)
        good=(st==200 and got==p and len(extra)==0)
        EV.add(event='tb_live_down',size=size,api_status=st,ok=good,sent_sha256=sha256(p),got_sha256=sha256(got),got_len=len(got),extra=len(extra))
        print('TB live down',size,'ok' if good else 'FAIL',st,len(got))
        if not good: live_ok=False
    res['D02_live_shared_down']=live_ok
    # 4) telemetry up: route UART->MQTT, send payload, query TB timeseries
    c=await holder.maybe(); await set_routes(c,4,0,0,EV,'D02_route_uart_mqtt')
    p_up=make_payload(128,'TB|TELEMETRY-UP|',seed='tbup1')
    start_ms=int(time.time()*1000)-1500
    uart.flush_input(); uart.write(p_up)
    await asyncio.sleep(2.5)
    want_b64=base64.b64encode(p_up).decode()
    stq,q=tb_request('GET', tb_attr_base()+f'/values/timeseries?keys=data&startTs={start_ms}&limit=50')
    found=None
    if isinstance(q,dict):
        vals=q.get('data') or []
        # sort by ts desc
        vals=sorted(vals,key=lambda x:x.get('ts',0),reverse=True)
        for v in vals:
            if v.get('value')==want_b64 or (isinstance(v.get('value'),str) and v['value'].strip('"')==want_b64):
                found=v; break
    if found is None and isinstance(q,dict) and q.get('data'):
        # record latest for diagnosis
        found={'ts':q['data'][0].get('ts'),'value_len':len(str(q['data'][0].get('value',''))),'matched':False}
    up_ok=bool(found and found.get('matched',True) and found.get('value') in (want_b64, '"'+want_b64+'"'))
    EV.add(event='tb_telemetry_up',api_status=stq,start_ms=start_ms,payload_len=len(p_up),payload_sha256=sha256(p_up),found=found,ok=up_ok,query_count=(len(q.get('data') or []) if isinstance(q,dict) else None))
    print('TB telemetry up:',up_ok,'status',stq,'found',bool(found))
    res['D02_telemetry_up']=up_ok
    # 5) ThingsBoard RPC attempts (read-only targets)
    uuid=env('IOTHUB_TB_DEVICE_UUID')
    # a) TB v2 twoway with raw v1 body
    st1,b1=http_json('POST', tb_base()+f'/api/rpc/twoway/{uuid}', body={'id':'tb-v1-envelope-1','version':'1.0','cmd':'config.get','args':{'domains':['datapipe']}}, headers={**tb_headers(),'Content-Type':'application/json'}, timeout=12)
    EV.add(event='tb_rpc_raw_v1',status=st1,body=str(b1)[:500])
    print('TB RPC raw v1 status',st1,str(b1)[:150])
    # b) TB v2 twoway standard method/params carrying v1 payload as params
    st2,b2=http_json('POST', tb_base()+f'/api/rpc/twoway/{uuid}', body={'method':'config.get','params':{'id':'tb-v1-in-params-1','version':'1.0','cmd':'config.get','args':{'domains':['datapipe']}}}, headers={**tb_headers(),'Content-Type':'application/json'}, timeout=12)
    EV.add(event='tb_rpc_method_params',status=st2,body=str(b2)[:500])
    print('TB RPC method/params status',st2,str(b2)[:150])
    rpc_ok=False
    res['D02_rpc_config']='NOT_COVERED_BY_TB_API_WRAPPER'
    # 6) F08 reconnect: switch to custom, set historical attr while offline, switch back TB, verify ignored then live works
    c=await holder.maybe()
    r2=await set_custom_config(c)
    ok_c,lastc=await wait_connected(holder,'custom',int(env('IOTHUB_CUSTOM_PORT')),timeout=15)
    EV.add(event='f08_switch_custom',ok=ok_c,response=mask(r2))
    print('F08 switch custom',ok_c)
    hist2=make_payload(64,'TB|HISTORICAL2|IGNORE|',seed='tbhist2')
    sh2,_=set_shared_data(hist2)
    EV.add(event='f08_set_hist2',status=sh2,payload_len=len(hist2))
    c=await holder.maybe()
    r3=await set_tb_config(c, env('IOTHUB_TB_TOKEN'))
    c=await holder.maybe(); await set_routes(c,0,0,1,EV,'F08_route_mqtt_uart')
    ok_conn2,last2=await wait_connected(holder,'tb_selfhost',int(env('IOTHUB_TB_PORT')),timeout=20)
    uart.flush_input(); await asyncio.sleep(4.0)
    hist2_bytes=await asyncio.to_thread(uart.read_for,0.2)
    f08_ign=bool(ok_conn2 and len(hist2_bytes)==0)
    EV.add(event='f08_historical2_not_forwarded',ok=f08_ign,bytes=len(hist2_bytes))
    print('F08 hist2 ignored',f08_ign,'bytes',len(hist2_bytes))
    live2=make_payload(128,'TB|LIVE2|AFTER-RECONNECT|',seed='tblive2')
    st_l2,_=set_shared_data(live2)
    got_l2=await read_uart_expect(uart,128,timeout=5.0)
    extra_l2=uart.read_for(0.1)
    f08_live=bool(st_l2==200 and got_l2==live2 and len(extra_l2)==0)
    EV.add(event='f08_live2_forwarded',ok=f08_live,api_status=st_l2,sent_sha256=sha256(live2),got_sha256=sha256(got_l2),got_len=len(got_l2),extra=len(extra_l2))
    print('F08 live2',f08_live)
    res['F08_reconnect']=bool(f08_ign and f08_live)
    # cleanup shared attributes data & probe
    std1,_=delete_shared_keys('data')
    std2,_=delete_shared_keys('dp05_probe')
    stg,attrs=tb_request('GET', tb_attr_base()+'/values/attributes/SHARED_SCOPE')
    EV.add(event='tb_attr_cleanup',delete_data_status=std1,delete_probe_status=std2,shared_after=attrs)
    print('cleanup shared attrs',std1,std2,attrs)
    # restore routes original
    c=await holder.maybe(); await set_routes(c,2,5,2,EV,'D02_restore_routes')
    res['ble_reconnects']=holder.reconnects
    EV.add(event='summary',phase='D2_tb',results=res)
    print('SUMMARY',json.dumps(res,ensure_ascii=False))
    uart.close(); await c.close()

asyncio.run(main())
