import asyncio, sys, json, time, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from r2lib import *
EV=Evidence(evidence_path('phase_c_r2.jsonl'), reset=True)

async def connect_ble_retry(timeout=25):
    deadline=time.time()+timeout; last=None
    while time.time()<deadline:
        try:
            c=await BleClient.connect(timeout=min(4,max(1,deadline-time.time())), address=env_addr())
            await c.login()
            return c
        except Exception as e:
            last=e
            await asyncio.sleep(0.4)
    raise RuntimeError(f'BLE reconnect failed: {last}')

async def mqtt_rpc(pc, req, timeout=6):
    mark=pc.mark()
    pc.publish(CUSTOM_RPC, json.dumps(req,separators=(',',':')), qos=1)
    deadline=time.time()+timeout
    while time.time()<deadline:
        hits=[]
        for m in pc.since(mark):
            if m['topic']!=CUSTOM_RESP: continue
            try: obj=json.loads(m['payload'].decode())
            except Exception: continue
            if str(obj.get('id'))==str(req.get('id')): hits.append(obj)
        if hits:
            await asyncio.sleep(0.05)
            allresp=[m for m in pc.since(mark) if m['topic']==CUSTOM_RESP]
            return hits[0], len(allresp)
        await asyncio.sleep(0.02)
    return None, 0

async def data_bidir_mqtt(c, uart, pc, name):
    await set_routes(c,4,0,1,EV,name+'_route')
    p1=make_payload(64,f'{name}|U2M|',seed=f'{name}-u2m')
    mark=pc.mark(); c.clear_data(); uart.flush_input()
    uart.write(p1)
    got1,_=await asyncio.to_thread(pc.wait_bytes, UP_TOPIC, len(p1), 4.0, mark, 0.1)
    extra_b=c.take_data(); extra_u=uart.read_for(0.05)
    ok1=(got1==p1 and len(extra_b)==0 and len(extra_u)==0)
    p2=make_payload(64,f'{name}|M2U|',seed=f'{name}-m2u')
    uart.flush_input(); c.clear_data(); mark2=pc.mark()
    pc.publish(DOWN_TOPIC,p2,qos=1)
    got2=uart.read_exact(len(p2),timeout=4.0,settle=0.05)
    await asyncio.sleep(0.35)
    up_extra=[m for m in pc.since(mark2) if m['topic']==UP_TOPIC]
    up_bytes=b''.join(m['payload'] for m in up_extra)
    extra_b2=c.take_data()
    ok2=(got2==p2 and len(up_bytes)==0 and len(extra_b2)==0)
    rec={'u2m_ok':ok1,'m2u_ok':ok2,'u2m_sent_len':len(p1),'u2m_got_len':len(got1),'u2m_sent_sha256':sha256(p1),'u2m_got_sha256':sha256(got1),
         'm2u_sent_len':len(p2),'m2u_got_len':len(got2),'m2u_sent_sha256':sha256(p2),'m2u_got_sha256':sha256(got2),
         'u2m_extra_ble':len(extra_b),'u2m_extra_uart':len(extra_u),'m2u_extra_up':len(up_bytes),'m2u_extra_ble':len(extra_b2)}
    EV.add(event='data_bidir_mqtt',name=name,**rec)
    return ok1 and ok2

async def run_case(pc, name, baud, bits, parity, stop, restore=False):
    # pre-state via BLE
    c=await open_session()
    st=await c.v1('device.status',{},timeout=15)
    pre_up=st['data'].get('uptime_ms'); pre_reset=st['data'].get('reset_reason')
    cfg=await c.v1('config.get',{'domains':['uart','mqtt']},timeout=15)
    await c.close()
    frame=f"{bits}{parity[0].upper()}{stop}"
    patch={'uart_baudrate':baud,'uart_data_bits':bits,'uart_stop_bits':stop,'uart_parity_mode':parity}
    req={'id':f'c-r2-{name}','version':'1.0','cmd':'config.set','args':{'patch':patch}}
    resp,count=await mqtt_rpc(pc,req,timeout=6)
    data=(resp or {}).get('data') or {}
    set_ok=bool(resp and resp.get('ok') and data.get('effect')=='reboot' and data.get('saved') is True
                and data.get('applied') is False and data.get('restart_required') is True)
    EV.add(event='c01_set',name=name,entry='mqtt',response=mask(resp),response_count=count,set_ok=set_ok)
    print(name,'rpc set:', 'OK' if set_ok else 'BAD', 'responses', count)
    if not set_ok:
        EV.add(event='c01',name=name,ok=False,reason='set_failed'); return False
    await asyncio.sleep(2.0)
    c2=await connect_ble_retry(timeout=25)
    st2=await c2.v1('device.status',{},timeout=15)
    post_up=st2['data'].get('uptime_ms'); post_reset=st2['data'].get('reset_reason')
    rebooted=bool(post_up is not None and pre_up is not None and post_up < pre_up)
    # wait mqtt reconnect
    t0=time.time(); mqtt_ok=False
    while time.time()-t0<15:
        stx=await c2.v1('device.status',{},timeout=10)
        m=stx['data'].get('mqtt') or {}
        if m.get('connected'):
            mqtt_ok=True; break
        await asyncio.sleep(0.4)
    info=await c2.v1('device.info',{})
    uc=await get_uart_config(c2)
    rt=await get_uart_runtime(c2)
    match,reason=uart_matches_saved_active(uc,rt.get('active'),baud,bits,parity,stop,frame)
    rt_ok=bool(rt.get('runtime_available') and rt.get('driver_installed') and match and rt.get('last_apply_error')=='' and rt.get('active'))
    exp={'uart_baudrate':baud,'uart_data_bits':bits,'uart_stop_bits':stop,'uart_parity_mode':parity,'uart_rx_gpio':18,'uart_tx_gpio':17}
    cfg_ok=(uc==exp)
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1'))
    serr=None; data_ok=False
    try:
        uart.configure(baud,bits,parity,stop)
        data_ok=await data_bidir_mqtt(c2,uart,pc,name)
    except Exception as e:
        serr=f'{type(e).__name__}: {e}'
    finally:
        uart.close()
    ok=bool(rebooted and mqtt_ok and cfg_ok and rt_ok and data_ok)
    rec={'event':'c01','name':name,'entry':'mqtt','ok':ok,'set_ok':set_ok,'rebooted':rebooted,
         'pre_uptime_ms':pre_up,'post_uptime_ms':post_up,'pre_reset_reason':pre_reset,'post_reset_reason':post_reset,
         'mqtt_reconnected':mqtt_ok,'mqtt_config':mask((await c2.v1('config.get',{'domains':['mqtt']},timeout=10)).get('data',{})),
         'device_info':mask(info),'uart_config':uc,'uart_runtime':{k:rt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},
         'active_match':match,'active_reason':reason,'rt_ok':rt_ok,'data_ok':data_ok,'serial_error':serr}
    EV.add(**rec)
    print(name,'=>','PASS' if ok else 'FAIL','reboot',rebooted,'mqtt',mqtt_ok,'cfg',cfg_ok,'rt',rt_ok,reason,'data',data_ok,serr)
    await c2.close()
    return ok

async def main():
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'), int(env('IOTHUB_CUSTOM_PORT','1883')), name='cpc')
    pc.connect(8); pc.subscribe(CUSTOM_RESP,1,5); pc.subscribe(UP_TOPIC,1,5)
    res={}
    res['C01-2']=await run_case(pc,'C01-2',19200,8,'none',1)
    res['C01-4']=await run_case(pc,'C01-4',57600,8,'odd',1)
    res['C01-6']=await run_case(pc,'C01-6',19200,8,'none',2)
    # restore original UART params via MQTT RPC too
    res['C01-restore']=await run_case(pc,'C01-restore',115200,8,'none',1)
    # restore original routes via BLE
    if res['C01-restore']:
        c=await open_session()
        await set_routes(c,2,5,2,EV,'C_restore_routes')
        dp=await get_datapipe(c)
        EV.add(event='C_restore_check',datapipe=dp,ok=(dp['saved']=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp['effective']==dp['saved'] and not dp['loopback']))
        await c.close()
    EV.add(event='summary',phase='C_r2',results=res)
    print('SUMMARY',json.dumps(res))
    pc.close()

asyncio.run(main())
