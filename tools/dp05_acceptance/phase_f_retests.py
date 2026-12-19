import asyncio, sys, json, time, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from r2lib import *
EV=Evidence(evidence_path('phase_f_r2.jsonl'), reset=True)
CMD_RX='6e400004-b5a3-f393-e0a9-e50e24dcca9e'

async def fast_config_set(c, patch, timeout=5.0):
    c.seq += 1; rid=f'fast-{c.seq}'
    req={'id':rid,'version':'1.0','cmd':'config.set','args':{'patch':patch}}
    if c.token: req['token']=c.token
    payload=(json.dumps(req,separators=(',',':'))+'\n').encode()
    for i in range(0,len(payload),200):
        await c.cli.write_gatt_char(CMD_RX, payload[i:i+200], response=True)
    deadline=time.time()+timeout
    while time.time()<deadline:
        if rid in c.pending: return c.pending.pop(rid)
        await asyncio.sleep(0.005)
    raise TimeoutError('fast config.set timeout')

def drain_uart(uart, duration=2.0, idle=0.3):
    end=time.time()+duration; last=time.time(); out=bytearray()
    while time.time()<end:
        b=uart.read_for(0.02)
        if b: out.extend(b); last=time.time()
        elif time.time()-last>idle: break
    return bytes(out)

async def f01_long_mqtt(c, uart, pc):
    # First isolate MQTT reassembly with BLE as destination
    await set_routes(c,0,0,2,EV,'F01_route_ble')
    ok_ble=True; recs=[]
    for r in range(3):
        p=make_payload(4096,f'F01B|LONG|R{r}|',seed=f'f01b-{r}')
        uart.flush_input(); c.clear_data(); mark=pc.mark()
        pc.publish(DOWN_TOPIC,p,qos=1)
        got=await c.wait_data(4096,timeout=5.0,settle=0.08)
        await asyncio.sleep(0.2)
        up=b''.join(x['payload'] for x in pc.since(mark) if x['topic']==UP_TOPIC)
        uextra=uart.read_for(0.05)
        good=(got==p and len(up)==0 and len(uextra)==0)
        rec={'dest':'ble','round':r,'ok':good,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),'extra_up':len(up),'extra_uart':len(uextra)}
        recs.append(rec); EV.add(event='F01',**rec); ok_ble &= good
    # Then UART destination (end-to-end gateway path)
    await set_routes(c,0,0,1,EV,'F01_route_uart')
    ok_uart=True
    for r in range(3):
        p=make_payload(4096,f'F01U|LONG|R{r}|',seed=f'f01u-{r}')
        uart.flush_input(); c.clear_data(); mark=pc.mark()
        pc.publish(DOWN_TOPIC,p,qos=1)
        got=uart.read_exact(4096,timeout=5.0,settle=0.05)
        await asyncio.sleep(0.2)
        up=b''.join(x['payload'] for x in pc.since(mark) if x['topic']==UP_TOPIC)
        ble=c.take_data(); extra=uart.read_for(0.05)
        good=(got==p and len(up)==0 and len(ble)==0 and len(extra)==0)
        rec={'dest':'uart','round':r,'ok':good,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),'extra_up':len(up),'extra_ble':len(ble),'extra_uart':len(extra)}
        recs.append(rec); EV.add(event='F01',**rec); ok_uart &= good
    print('F01 ble',ok_ble,'uart',ok_uart)
    return bool(ok_ble and ok_uart), {'mqtt_to_ble':ok_ble,'mqtt_to_uart':ok_uart}

async def f07_agg_overlap(c, uart, pc):
    await set_routes(c,4,0,0,EV,'F07_route')
    ok=True; recs=[]
    plans=[([100,300,200],[0.20,0.05,0.05]),
           ([256,256,64,128],[0.0,0.20,0.05,0.05]),
           ([180,200,320],[0.12,0.15,0.05]),
           ([250,6,250,194],[0.0,0.21,0.02,0.05])]
    for r in range(12):
        sizes,sleeps=plans[r%len(plans)]
        chunks=[make_payload(n,f'F07|R{r:02d}|C{i}|',seed=f'f07-{r}-{i}') for i,n in enumerate(sizes)]
        full=b''.join(chunks)
        mark=pc.mark(); c.clear_data(); uart.flush_input()
        for ch,sl in zip(chunks,sleeps):
            uart.write(ch)
            if sl: await asyncio.sleep(sl)
        await asyncio.sleep(0.30)
        msgs=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        got=b''.join(m['payload'] for m in msgs)
        good=(got==full)
        rec={'round':r,'ok':good,'chunk_lens':sizes,'total':len(full),'got_len':len(got),'sent_sha256':sha256(full),'got_sha256':sha256(got),'up_msg_count':len(msgs),'up_msg_lens':[len(m['payload']) for m in msgs]}
        recs.append(rec); EV.add(event='F07',**rec); ok &= good
        if not good: print('F07 FAIL',r,len(got),len(full)); break
        await asyncio.sleep(0.1)
    print('F07', 'PASS' if ok else 'FAIL')
    return ok, recs

async def f05_switch(c, uart, pc):
    res=[]
    ok_all=True
    for trial in range(3):
        await set_routes(c,0,0,1,EV,f'F05_trial{trial}_route_before')
        await asyncio.sleep(0.35)
        p=make_payload(4096,f'F05|STALE|T{trial}|',seed=f'f05-{trial}')
        uart.flush_input(); c.clear_data(); mark=pc.mark()
        # publish whole message first; wait until UART starts receiving (message queued, delivery in progress)
        pc.publish(DOWN_TOPIC,p,qos=1)
        head=uart.read_exact(512,timeout=2.0,settle=0.01)
        t_switch=time.time()
        resp=await fast_config_set(c,{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':2})
        switch_ms=round((time.time()-t_switch)*1000,1)
        # drain rest of UART allowed prefix; check BLE got no stale bytes
        await asyncio.sleep(0.5)
        rest=drain_uart(uart,duration=1.0,idle=0.2)
        uart_total=head+rest
        stale_ble=c.take_data()
        prefix_ok=(len(uart_total)<=4096 and p.startswith(uart_total))
        stale_ok=(len(stale_ble)==0)
        # new route works: publish new marker -> BLE
        p2=make_payload(128,f'F05|NEW|T{trial}|',seed=f'f05new-{trial}')
        pc.publish(DOWN_TOPIC,p2,qos=1)
        got_new=await c.wait_data(128,timeout=3.0,settle=0.05)
        new_ok=(got_new==p2)
        dp=await get_datapipe(c)
        cfg_ok=(resp.get('ok') and dp['saved']=={'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':2} and dp['effective']==dp['saved'])
        ok=bool(prefix_ok and stale_ok and new_ok and cfg_ok)
        rec={'trial':trial,'ok':ok,'switch_latency_ms':switch_ms,'uart_received_bytes':len(uart_total),'uart_is_prefix':prefix_ok,
             'stale_ble_bytes':len(stale_ble),'new_ble_ok':new_ok,'new_ble_len':len(got_new),'config_set_ok':bool(cfg_ok),'datapipe':dp}
        res.append(rec); EV.add(event='F05',**rec); ok_all &= ok
        print('F05 trial',trial,ok,'uart',len(uart_total),'stale_ble',len(stale_ble),'switch_ms',switch_ms)
        # restore route MQTT->UART and drain
        c2=await open_session() if not c.cli.is_connected else c
        await set_routes(c2,0,0,1,EV,f'F05_trial{trial}_route_after')
        await asyncio.sleep(0.3); drain_uart(uart,duration=0.3,idle=0.1)
    return ok_all, res

async def f02_disconnect(c, uart, pc):
    await set_routes(c,0,0,1,EV,'F02_route')
    # pre-build 12 messages 4096B with distinct tags
    msgs=[make_payload(4096,f'F02|MSGDROP|R{r:02d}|',seed=f'f02-{r}') for r in range(12)]
    uart.flush_input(); c.clear_data()
    # start publish burst in thread and trigger MQTT restart mid-stream by changing backend string
    async def pub_burst():
        infos=[]
        for m in msgs:
            infos.append(pc.client.publish(DOWN_TOPIC,m,qos=1,retain=False))
        return infos
    t0=time.time()
    pub_task=asyncio.create_task(pub_burst())
    await asyncio.sleep(0.02)
    await asyncio.sleep(0.3)  # ensure previous CMD rate gap not relevant
    # change backend to alternate custom string to force MQTT client restart mid-burst
    try:
        resp=await fast_config_set(c,{'mqtt_backend':'custom_alt'},timeout=5.0)
    except Exception as e:
        resp={'error':str(e)}
    infos=await pub_task
    for i in infos:
        try: await asyncio.to_thread(i.wait_for_publish,3)
        except Exception: pass
    # collect UART bytes for a while
    got=drain_uart(uart,duration=4.0,idle=0.5)
    # analyze complete 4096 frames
    full=len(got)//4096
    tail=len(got)%4096
    frames_ok=0
    for i in range(full):
        block=got[i*4096:(i+1)*4096]
        if block in msgs: frames_ok+=1
    # wait for alternate backend MQTT reconnect
    deadline=time.time()+20; connected=False
    while time.time()<deadline:
        try:
            st=await c.v1('device.status',{},timeout=8)
            if (st.get('data',{}).get('mqtt') or {}).get('connected'):
                connected=True; break
        except Exception:
            pass
        await asyncio.sleep(0.4)
    ok_no_prefix=(tail==0 and frames_ok==full)
    # next message after reconnect must arrive intact (backend custom_alt uses same custom topics)
    next_ok=False; next_len=0
    if connected:
        pnext=make_payload(128,'F02|NEXT-AFTER-RECONNECT|',seed='f02next')
        uart.flush_input(); pc.publish(DOWN_TOPIC,pnext,qos=1)
        g=uart.read_exact(128,timeout=4.0,settle=0.05)
        next_ok=(g==pnext); next_len=len(g)
    # restore backend custom (non-alt) for following tests
    try:
        resp2=await fast_config_set(c,{'mqtt_backend':'custom'},timeout=5.0)
    except Exception as e:
        resp2={'error':str(e)}
    # wait reconnect custom
    deadline=time.time()+20; connected2=False
    while time.time()<deadline:
        try:
            st=await c.v1('device.status',{},timeout=8)
            if (st.get('data',{}).get('mqtt') or {}).get('connected'):
                connected2=True; break
        except Exception:
            pass
        await asyncio.sleep(0.4)
    rec={'event':'F02','ok':bool(ok_no_prefix and next_ok),'received_bytes':len(got),'complete_frames':full,'frames_match':frames_ok,'tail_bytes':tail,
         'no_residual_prefix':ok_no_prefix,'reconnected_after_stop':connected,'next_message_ok':next_ok,'next_len':next_len,
         'mock_backend_resp':mask(resp) if isinstance(resp,dict) else None,'restore_backend_resp':mask(resp2) if isinstance(resp2,dict) else None,
         'restored_connected':connected2,'sent_messages':len(msgs),'elapsed_s':round(time.time()-t0,2)}
    EV.add(**rec)
    print('F02',rec)
    return rec['ok'], rec

async def main():
    c=await open_session()
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'), int(env('IOTHUB_CUSTOM_PORT','1883')), name='fpc')
    pc.connect(8); pc.subscribe(UP_TOPIC,1,5)
    res={}
    res['F01'],f01d=await f01_long_mqtt(c,uart,pc); res['F01_detail']=f01d
    res['F07'],_=await f07_agg_overlap(c,uart,pc)
    await c.close(); c=await open_session()
    res['F05'],_=await f05_switch(c,uart,pc)
    await c.close(); c=await open_session()
    res['F02'],f02rec=await f02_disconnect(c,uart,pc)
    try:
        if c.cli.is_connected:
            await set_routes(c,2,5,2,EV,'F_restore_routes')
    except Exception:
        try:
            c=await open_session(); await set_routes(c,2,5,2,EV,'F_restore_routes')
        except Exception: pass
    res['F06']='NOT_COVERED'
    res['F08']='SEE_D2_THINGSBOARD'
    res['F09']='PASS_COVERED_BY_C01'
    res['F10']='NOT_COVERED'
    EV.add(event='summary',phase='F_r2',results=res)
    print('SUMMARY',json.dumps(res))
    uart.close(); pc.close()
    try: await c.close()
    except Exception: pass

asyncio.run(main())
