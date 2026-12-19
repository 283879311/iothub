import asyncio, os, sys, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from r2lib import *
EV=Evidence(evidence_path('phase_f_retry.jsonl'), reset=True)
CMD_RX='6e400004-b5a3-f393-e0a9-e50e24dcca9e'
async def fast_config_set(c, patch, timeout=5.0):
    c.seq+=1; rid=f'fast-{c.seq}'
    req={'id':rid,'version':'1.0','cmd':'config.set','args':{'patch':patch}}
    if c.token: req['token']=c.token
    payload=(json.dumps(req,separators=(',',':'))+'\n').encode()
    for i in range(0,len(payload),200):
        await c.cli.write_gatt_char(CMD_RX,payload[i:i+200],response=True)
    deadline=time.time()+timeout
    while time.time()<deadline:
        if rid in c.pending: return c.pending.pop(rid)
        await asyncio.sleep(0.005)
    raise TimeoutError('fast config timeout')

async def f07(c,uart,pc):
    await set_routes(c,4,0,0,EV,'F07_retry_route')
    okall=True; out=[]
    plans=[([100,300,200],[0.20,0.05,0.05]),
           ([256,256,64,128],[0.0,0.20,0.05,0.05]),
           ([180,200,320],[0.12,0.15,0.05]),
           ([250,6,250,194],[0.0,0.21,0.02,0.05]),
           ([128,128,128,128,128],[0.24,0.01,0.24,0.01,0.24])]
    for r in range(15):
        sizes,sleeps=plans[r%len(plans)]
        chunks=[make_payload(n,f'F07R|R{r:02d}|C{i}|',seed=f'f07r-{r}-{i}') for i,n in enumerate(sizes)]
        full=b''.join(chunks)
        mark=pc.mark(); c.clear_data(); uart.flush_input()
        for ch,sl in zip(chunks,sleeps):
            uart.write(ch)
            if sl: await asyncio.sleep(sl)
        try:
            b,msgs=await asyncio.to_thread(pc.wait_bytes, UP_TOPIC, len(full), 3.0, mark, 0.2)
        except Exception as e:
            b=b''; msgs=[]
        await asyncio.sleep(0.1)
        allmsgs=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        got=b''.join(m['payload'] for m in allmsgs)
        ok=(got==full)
        rec={'event':'F07_retry','round':r,'ok':ok,'chunk_lens':sizes,'total':len(full),'got_len':len(got),'sent_sha256':sha256(full),'got_sha256':sha256(got),'up_msgs':len(allmsgs),'up_lens':[len(m['payload']) for m in allmsgs]}
        EV.add(**rec); out.append(rec); okall &= ok
        print('F07r',r,'PASS' if ok else 'FAIL',len(got),'/',len(full))
    return okall,out

async def f02_ble(c,pc):
    await set_routes(c,0,0,2,EV,'F02b_route')
    msgs=[make_payload(4096,f'F02B|MSG|R{r:02d}|',seed=f'f02b-{r}') for r in range(12)]
    c.clear_data(); uart=None
    t0=time.time()
    async def burst():
        infos=[pc.client.publish(DOWN_TOPIC,m,qos=1,retain=False) for m in msgs]
        return infos
    pubtask=asyncio.create_task(burst())
    await asyncio.sleep(0.02)
    await asyncio.sleep(0.30)
    try:
        resp=await fast_config_set(c,{'mqtt_backend':'custom_alt'},timeout=5.0)
    except Exception as e:
        resp={'error':str(e)}
    infos=await pubtask
    for i in infos:
        try: await asyncio.to_thread(i.wait_for_publish,3)
        except Exception: pass
    # wait BLE bytes to settle
    end=time.time()+3.0; last=time.time(); lastlen=0
    while time.time()<end:
        cur=len(c.data_buf)
        if cur!=lastlen: lastlen=cur; last=time.time()
        elif time.time()-last>0.4: break
        await asyncio.sleep(0.02)
    got=c.take_data()
    full=len(got)//4096; tail=len(got)%4096
    frames_ok=sum(1 for i in range(full) if got[i*4096:(i+1)*4096] in msgs)
    ok_no_prefix=(tail==0 and frames_ok==full)
    # wait reconnect and next message
    deadline=time.time()+20; connected=False
    while time.time()<deadline:
        try:
            st=await c.v1('device.status',{},timeout=8)
            if (st.get('data',{}).get('mqtt') or {}).get('connected'): connected=True; break
        except Exception: pass
        await asyncio.sleep(0.4)
    pnext=make_payload(128,'F02B|NEXT|',seed='f02bnext')
    next_ok=False; nextlen=0
    if connected:
        c.clear_data(); pc.publish(DOWN_TOPIC,pnext,qos=1)
        g=await c.wait_data(128,timeout=4.0,settle=0.05)
        next_ok=(g==pnext); nextlen=len(g)
    try: resp2=await fast_config_set(c,{'mqtt_backend':'custom'},timeout=5.0)
    except Exception as e: resp2={'error':str(e)}
    deadline=time.time()+20; connected2=False
    while time.time()<deadline:
        try:
            st=await c.v1('device.status',{},timeout=8)
            if (st.get('data',{}).get('mqtt') or {}).get('connected'): connected2=True; break
        except Exception: pass
        await asyncio.sleep(0.4)
    await set_routes(c,2,5,2,EV,'F02b_restore_route')
    rec={'event':'F02_ble','ok':bool(ok_no_prefix and next_ok),'received_bytes':len(got),'complete_frames':full,'frames_match':frames_ok,'tail_bytes':tail,
         'no_residual_prefix':ok_no_prefix,'reconnected':connected,'next_ok':next_ok,'next_len':nextlen,
         'restore_resp':mask(resp2) if isinstance(resp2,dict) else None,'restored_connected':connected2,'sent_messages':len(msgs),'elapsed_s':round(time.time()-t0,2)}
    EV.add(**rec); print('F02b',rec)
    return rec['ok'],rec

async def main():
    c=await open_session()
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'), int(env('IOTHUB_CUSTOM_PORT','1883')), name='fretry')
    pc.connect(8); pc.subscribe(UP_TOPIC,1,5)
    res={}
    res['F07'],f07out=await f07(c,uart,pc)
    await c.close(); c=await open_session()
    res['F02'],f02rec=await f02_ble(c,pc)
    EV.add(event='summary',retry=res)
    print('SUMMARY',json.dumps(res))
    uart.close(); pc.close(); await c.close()
asyncio.run(main())
