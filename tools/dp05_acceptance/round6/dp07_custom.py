import asyncio, json, os, sys, time
from pathlib import Path
sys.path.insert(0, '/tmp/dp07-r6/tools/dp05_acceptance')
from r2lib import *
EV=Evidence('/tmp/dp07-r6/evidence/A07_custom_compat_4096.jsonl', reset=True)
EXPECT_SHA='7c370682c'; EXPECT_DEV='IotHub-C8E4'
BASE=json.loads(Path('/tmp/dp07-r6/state/baseline.json').read_text())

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

def parse_json_msg(m):
    try: return json.loads(m['payload'].decode())
    except Exception: return None

async def wait_mqtt_state(c, backend, port, timeout=25):
    t0=time.time(); last=None
    while time.time()-t0<timeout:
        st=await c.v1('device.status',{},timeout=10)
        cfg=await c.v1('config.get',{'domains':['mqtt']},timeout=10)
        mq=(cfg.get('data') or {}).get('mqtt') or {}
        md=(st.get('data') or {}).get('mqtt') or {}
        last=(mq,md)
        if mq.get('mqtt_backend')==backend and mq.get('mqtt_port')==port and md.get('connected') is True:
            return True,mq,md,st
        await asyncio.sleep(0.5)
    return False,(last[0] if last else None),(last[1] if last else None),None

async def set_route(c,u,b,m,label):
    r=await c.v1('config.set',{'patch':{'data_route_uart1':u,'data_route_ble':b,'data_route_mqtt':m}},timeout=20)
    dp=await get_datapipe(c)
    want={'data_route_uart1':u,'data_route_ble':b,'data_route_mqtt':m}
    ok=bool(r.get('ok') and dp.get('saved')==want and dp.get('effective')==dp.get('saved') and dp.get('loopback') is False and dp.get('mqtt_exclusive')==bool((m&1) and not (b&1)))
    EV.add(event='route_set',label=label,want=[u,b,m],response=mask(r),datapipe=dp,ok=ok)
    if not ok: raise RuntimeError(f'route set {label} failed: {mask(r)} {dp}')
    await asyncio.sleep(0.25)
    return dp

def first_diff(a,b):
    return next((i for i,(x,y) in enumerate(zip(a,b)) if x!=y), None if len(a)==len(b) else min(len(a),len(b)))

async def main():
    # Preflight custom broker before changing device config
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='dp07cp')
    pc.connect(8)
    sub_rpc=pc.subscribe(CUSTOM_RESP,1,5)
    sub_up=pc.subscribe(UP_TOPIC,1,5)
    EV.add(event='custom_broker_preflight',connected=True,rpc_suback=sub_rpc,up_suback=sub_up)
    print('custom broker preflight ok suback',sub_rpc,sub_up)

    c=await open_session()
    info=await c.v1('device.info',{},timeout=10)
    if not (info.get('ok') and (info.get('data') or {}).get('build_sha')==EXPECT_SHA and (info.get('data') or {}).get('device_id')==EXPECT_DEV):
        await c.close(); pc.close(); raise RuntimeError('identity mismatch')
    st0=await c.v1('device.status',{},timeout=15); d0=st0.get('data') or {}
    up0=d0.get('uptime_ms'); reset0=d0.get('reset_reason')
    cfg0=await c.v1('config.get',{'domains':['mqtt','uart','datapipe']},timeout=20); dc0=cfg0.get('data') or {}
    EV.add(event='start_state',device_info=mask(info),uptime_ms=up0,reset_reason=reset0,mqtt=mask_net(dc0.get('mqtt') or {}),uart=dc0.get('uart'),datapipe=dc0.get('datapipe'))
    assert (dc0.get('uart') or {}).get('uart_baudrate')==115200
    assert (dc0.get('datapipe') or {}).get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}

    # BLE v1 native read commands
    b_uart=await c.v1('config.get',{'domains':['uart','datapipe']},timeout=15)
    b_rt=await c.v1('uart.runtime',{},timeout=15)
    ble_ok=bool(b_uart.get('ok') and b_rt.get('ok') and (b_uart.get('data') or {}).get('datapipe',{}).get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}
                  and (b_rt.get('data') or {}).get('runtime_available') and (b_rt.get('data') or {}).get('driver_installed'))
    EV.add(event='ble_v1_native',config_get=mask(b_uart),uart_runtime=mask(b_rt),ok=ble_ok)
    print('BLE v1 ok',ble_ok)
    if not ble_ok: await c.close(); pc.close(); raise RuntimeError('BLE v1 check failed')

    # Switch to custom MQTT via BLE config.set
    patch={'mqtt_backend':'custom','mqtt_host':env('IOTHUB_CUSTOM_HOST',required=True),'mqtt_port':int(env('IOTHUB_CUSTOM_PORT','1883')),'mqtt_use_tls':False,'token_clear':True}
    r=await c.v1('config.set',{'patch':patch},timeout=20)
    ok_state,mq,md,stx=await wait_mqtt_state(c,'custom',int(env('IOTHUB_CUSTOM_PORT','1883')),timeout=25)
    EV.add(event='switch_custom',response=mask(r),response_effect=(r.get('data') or {}).get('effect') if isinstance(r.get('data'),dict) else None,
           connected=ok_state,mqtt=mask_net(mq or {}),status_mqtt=md,ok=bool(r.get('ok') and ok_state))
    print('switch custom',ok_state,'resp',json.dumps(mask(r),ensure_ascii=False)[:300],'mqtt',mask(mq))
    if not (r.get('ok') and ok_state):
        await c.close(); pc.close(); raise RuntimeError(f'custom switch failed {mask(r)}')
    upc=(stx.get('data') or {}).get('uptime_ms') if stx else None
    if upc is not None and up0 is not None and upc<up0:
        await c.close(); pc.close(); raise RuntimeError('unexpected reboot on mqtt subsys change')

    # Custom native v1 RPC via iothub/rpc
    time.sleep(0.4)
    mark=pc.mark()
    req1={"id":"dp07-custom-rpc-1","version":"1.0","cmd":"config.get","args":{"domains":["datapipe"]}}
    pc.publish(CUSTOM_RPC,json.dumps(req1,separators=(',',':')),1,timeout=8)
    m1=await asyncio.to_thread(pc.wait_for, lambda m: m['topic']==CUSTOM_RESP and isinstance(parse_json_msg(m),dict) and parse_json_msg(m).get('id')=='dp07-custom-rpc-1', 10, mark, 0.01)
    p1=parse_json_msg(m1) if m1 else None
    rpc_ok=bool(p1 and p1.get('id')=='dp07-custom-rpc-1' and type(p1.get('id')) is str and p1.get('ok') is True and isinstance(p1.get('data'),dict)
                and (p1['data'].get('datapipe') or {}).get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2})
    EV.add(event='custom_rpc_native',request=req1,response=mask(p1) if p1 else None,topic=m1['topic'] if m1 else None,rpc_ok=rpc_ok)
    print('custom native rpc',rpc_ok,json.dumps(mask(p1),ensure_ascii=False)[:300])
    if not rpc_ok: await c.close(); pc.close(); raise RuntimeError('custom native RPC failed')

    # Custom wrapper-shaped rejection (no top-level version)
    time.sleep(0.4)
    mark=pc.mark()
    req2={"method":"config.get","params":{"id":"dp07-custom-wrapper","version":"1.0","cmd":"config.get","args":{"domains":["datapipe"]}}}
    pc.publish(CUSTOM_RPC,json.dumps(req2,separators=(',',':')),1,timeout=8)
    m2=await asyncio.to_thread(pc.wait_for, lambda m: m['topic']==CUSTOM_RESP and isinstance(parse_json_msg(m),dict) and parse_json_msg(m).get('error')=='unsupported_version', 10, mark, 0.01)
    p2=parse_json_msg(m2) if m2 else None
    rej_ok=bool(p2=={'success':False,'error':'unsupported_version'})
    EV.add(event='custom_rpc_wrapper_reject',request=req2,response=p2,topic=m2['topic'] if m2 else None,reject_ok=rej_ok,
           success_false=bool(p2 and p2.get('success') is False),error=p2.get('error') if p2 else None,id_absent=bool(p2 is not None and 'id' not in p2))
    print('custom wrapper reject',rej_ok,p2)
    if not rej_ok: await c.close(); pc.close(); raise RuntimeError('custom wrapper rejection failed')

    # 4096 B long messages in six data directions (route changes via BLE config.set)
    uart=Uart(env_uart_port()); uart.configure(115200,8,'none',1)
    res={}
    try:
        # UART -> BLE
        await set_route(c,2,1,0,'4096_u2b')
        p=make_payload(4096,'DP07|4096|U2B|',seed='dp07-4096-u2b')
        c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input)
        await asyncio.to_thread(uart.write,p)
        got=await c.wait_data(4096,timeout=15.0,settle=0.3)
        await asyncio.sleep(0.2); got+=c.take_data()
        extra_u=await asyncio.to_thread(uart.read_for,0.2)
        notifs=c.data_log_since(lm)
        ok=bool(got==p and len(extra_u)==0 and len(got)==4096)
        rec={'ok':ok,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),'first_diff':first_diff(p,got),
             'extra_uart':len(extra_u),'notification_count':len(notifs),'notif_total':sum(x['len'] for x in notifs)}
        EV.add(event='long_4096',dir='uart1_to_ble',**rec); res['uart1_to_ble']=rec; print('4096 u2b',ok,len(got),rec['first_diff'],len(notifs))
        if not ok: raise RuntimeError('4096 uart->ble failed')

        # BLE -> UART
        await set_route(c,0,1,0,'4096_b2u')
        p=make_payload(4096,'DP07|4096|B2U|',seed='dp07-4096-b2u')
        await asyncio.to_thread(uart.flush_input); c.clear_data(); lm=c.data_log_mark()
        await c.data_write(p,chunk=240,response=True)
        got=await asyncio.to_thread(uart.read_exact,4096,15.0,0.1)
        await asyncio.sleep(0.2); extra_u=await asyncio.to_thread(uart.read_for,0.2); extra_b=c.take_data(); notifs=c.data_log_since(lm)
        ok=bool(got==p and len(extra_u)==0 and len(extra_b)==0 and len(notifs)==0)
        rec={'ok':ok,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),'first_diff':first_diff(p,got),
             'extra_uart':len(extra_u),'extra_ble':len(extra_b),'notification_count':len(notifs)}
        EV.add(event='long_4096',dir='ble_to_uart1',**rec); res['ble_to_uart1']=rec; print('4096 b2u',ok,len(got),rec['first_diff'],'extra',len(extra_u),len(extra_b))
        if not ok: raise RuntimeError('4096 ble->uart failed')

        # UART -> MQTT
        await set_route(c,4,0,0,'4096_u2m')
        p=make_payload(4096,'DP07|4096|U2M|',seed='dp07-4096-u2m')
        await asyncio.to_thread(uart.flush_input); c.clear_data(); mark=pc.mark()
        await asyncio.to_thread(uart.write,p)
        got,_=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,4096,15.0,mark,0.3)
        await asyncio.sleep(0.2)
        msgs=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        total=sum(len(m['payload']) for m in msgs); extra_b=c.take_data(); extra_u=await asyncio.to_thread(uart.read_for,0.2)
        ok=bool(got==p and total==4096 and len(extra_b)==0 and len(extra_u)==0)
        rec={'ok':ok,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),'first_diff':first_diff(p,got),
             'mqtt_msgs':len(msgs),'mqtt_total':total,'extra_ble':len(extra_b),'extra_uart':len(extra_u)}
        EV.add(event='long_4096',dir='uart1_to_mqtt',**rec); res['uart1_to_mqtt']=rec; print('4096 u2m',ok,len(got),total,len(msgs),rec['first_diff'],'extra',len(extra_b),len(extra_u))
        if not ok: raise RuntimeError('4096 uart->mqtt failed')

        # MQTT -> UART
        await set_route(c,0,0,1,'4096_m2u')
        p=make_payload(4096,'DP07|4096|M2U|',seed='dp07-4096-m2u')
        await asyncio.to_thread(uart.flush_input); c.clear_data()
        pc.publish(DOWN_TOPIC,p,1,timeout=8)
        got=await asyncio.to_thread(uart.read_exact,4096,15.0,0.1)
        await asyncio.sleep(0.2); extra_u=await asyncio.to_thread(uart.read_for,0.2); extra_b=c.take_data()
        ok=bool(got==p and len(extra_u)==0 and len(extra_b)==0)
        rec={'ok':ok,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),'first_diff':first_diff(p,got),
             'extra_uart':len(extra_u),'extra_ble':len(extra_b)}
        EV.add(event='long_4096',dir='mqtt_to_uart1',**rec); res['mqtt_to_uart1']=rec; print('4096 m2u',ok,len(got),rec['first_diff'],'extra',len(extra_u),len(extra_b))
        if not ok: raise RuntimeError('4096 mqtt->uart failed')

        # BLE -> MQTT
        await set_route(c,0,4,0,'4096_b2m')
        p=make_payload(4096,'DP07|4096|B2M|',seed='dp07-4096-b2m')
        await asyncio.to_thread(uart.flush_input); c.clear_data(); mark=pc.mark()
        await c.data_write(p,chunk=240,response=True)
        got,_=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,4096,15.0,mark,0.3)
        await asyncio.sleep(0.2)
        msgs=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        total=sum(len(m['payload']) for m in msgs); extra_b=c.take_data(); extra_u=await asyncio.to_thread(uart.read_for,0.2)
        ok=bool(got==p and total==4096 and len(extra_b)==0 and len(extra_u)==0)
        rec={'ok':ok,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),'first_diff':first_diff(p,got),
             'mqtt_msgs':len(msgs),'mqtt_total':total,'extra_ble':len(extra_b),'extra_uart':len(extra_u)}
        EV.add(event='long_4096',dir='ble_to_mqtt',**rec); res['ble_to_mqtt']=rec; print('4096 b2m',ok,len(got),total,len(msgs),rec['first_diff'],'extra',len(extra_b),len(extra_u))
        if not ok: raise RuntimeError('4096 ble->mqtt failed')

        # MQTT -> BLE
        await set_route(c,0,0,2,'4096_m2b')
        p=make_payload(4096,'DP07|4096|M2B|',seed='dp07-4096-m2b')
        c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input)
        pc.publish(DOWN_TOPIC,p,1,timeout=8)
        got=await c.wait_data(4096,timeout=15.0,settle=0.3)
        await asyncio.sleep(0.2); got+=c.take_data()
        extra_u=await asyncio.to_thread(uart.read_for,0.2); notifs=c.data_log_since(lm)
        ok=bool(got==p and len(extra_u)==0 and len(got)==4096)
        rec={'ok':ok,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),'first_diff':first_diff(p,got),
             'extra_uart':len(extra_u),'notification_count':len(notifs),'notif_total':sum(x['len'] for x in notifs)}
        EV.add(event='long_4096',dir='mqtt_to_ble',**rec); res['mqtt_to_ble']=rec; print('4096 m2b',ok,len(got),rec['first_diff'],len(notifs))
        if not ok: raise RuntimeError('4096 mqtt->ble failed')
    finally:
        uart.close()

    # Restore original routes via BLE config.set; leave MQTT on custom for next stage
    dp=await set_route(c,2,5,2,'4096_restore_routes')
    restore_ok=bool(dp.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp.get('effective')==dp.get('saved') and dp.get('loopback') is False and dp.get('mqtt_exclusive') is False)
    await asyncio.sleep(0.5)
    st1=await c.v1('device.status',{},timeout=15); d1=st1.get('data') or {}
    no_reboot=bool(c.cli.is_connected and up0 is not None and d1.get('uptime_ms') is not None and d1.get('uptime_ms')>up0 and d1.get('reset_reason')==reset0)
    overall=bool(all(v['ok'] for v in res.values()) and rpc_ok and rej_ok and ble_ok and restore_ok and no_reboot)
    EV.add(event='custom_summary',overall_ok=overall,results={k:v['ok'] for k,v in res.items()},rpc_ok=rpc_ok,reject_ok=rej_ok,
           ble_v1_ok=ble_ok,routes_restored=restore_ok,no_reboot=no_reboot,uptime_before=up0,uptime_after=d1.get('uptime_ms'),reset_before=reset0,reset_after=d1.get('reset_reason'),device_left_on='custom')
    print('SUMMARY custom overall',overall,'routes_restored',restore_ok,'no_reboot',no_reboot,'device_left_on custom')
    await c.close(); pc.close()

asyncio.run(main())
