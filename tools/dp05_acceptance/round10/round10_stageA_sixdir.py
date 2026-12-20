import asyncio, sys, json, time
sys.path.insert(0, '/tmp/dp07c-20261220')
from dp07a_lib import *
EV=Evidence('/tmp/dp07c-20261220/evidence/round10_stageA_sixdir.jsonl', reset=True)

def monitor_uart(uart, n, timeout=15.0):
    out=bytearray(); t0=time.monotonic(); dl=t0+timeout; reached=None
    while time.monotonic()<dl and len(out)<n:
        b=uart.ser.read(4096)
        if b:
            out.extend(b)
            if len(out)>=n and reached is None:
                reached=time.monotonic()-t0; dl=time.monotonic()+1.0
        else:
            time.sleep(0.002)
    # if reached, continue monitoring at least 1s
    while reached is not None and time.monotonic()<dl:
        b=uart.ser.read(4096)
        if b:
            out.extend(b)
            dl=time.monotonic()+1.0
        else:
            time.sleep(0.002)
    if reached is None and len(out)>=n:
        reached=time.monotonic()-t0
    return bytes(out), reached, round(time.monotonic()-t0,3)

async def wait_ble_monitor(c,n,timeout=15.0):
    t0=time.monotonic(); dl=t0+timeout; reached=None
    while time.monotonic()<dl and len(c.data_buf)<n:
        await asyncio.sleep(0.002)
    if len(c.data_buf)>=n:
        reached=time.monotonic()-t0
        await asyncio.sleep(1.0)
    got=c.take_data()
    return got, reached, round(time.monotonic()-t0,3)

async def wait_mqtt_monitor(pc,mark,n,timeout=15.0):
    t0=time.monotonic(); dl=t0+timeout; reached=None
    while time.monotonic()<dl:
        total=sum(len(m['payload']) for m in pc.since(mark) if m['topic']==UP_TOPIC)
        if total>=n:
            reached=time.monotonic()-t0
            await asyncio.sleep(1.0)
            break
        await asyncio.sleep(0.005)
    msgs=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
    got=b''.join(m['payload'] for m in msgs)
    return got, reached, round(time.monotonic()-t0,3), msgs

async def run_direction(c,uart,pc,label,src,dst,route,rounds=3):
    await set_routes_ble(c,*route,f'ROUND10_A_{label}',EV)
    await asyncio.sleep(0.2)
    mtu=((await c.v1('device.status',{},timeout=10)).get('data') or {}).get('ble',{}).get('mtu') or 256
    bchunk=max(20,min(240,mtu-3))
    recs=[]; allok=True
    for r in range(rounds):
        p=make_payload(4096,f'R10|A|{label}|R{r}|',seed=f'r10a-{label}-{r}')
        c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
        mark=pc.mark()
        t0=time.monotonic(); got=None; reached=None; el=None; extra_uart=b''; extra_ble=b''; extra_up=b''
        if label=='u2b':
            await asyncio.to_thread(uart.write,p)
            got,reached,el=await wait_ble_monitor(c,4096,15.0)
            extra_uart=await asyncio.to_thread(uart.read_for,1.0)
            extra_up=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
        elif label=='b2u':
            await c.data_write(p,chunk=bchunk,response=True)
            got,reached,el=await asyncio.to_thread(monitor_uart,uart,4096,15.0)
            extra_ble=c.take_data()
            extra_up=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
        elif label=='u2m':
            await asyncio.to_thread(uart.write,p)
            got,reached,el,msgs=await wait_mqtt_monitor(pc,mark,4096,15.0)
            extra_ble=c.take_data(); extra_uart=await asyncio.to_thread(uart.read_for,1.0)
        elif label=='m2u':
            pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
            got,reached,el=await asyncio.to_thread(monitor_uart,uart,4096,15.0)
            extra_ble=c.take_data(); extra_up=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
        elif label=='b2m':
            await c.data_write(p,chunk=bchunk,response=True)
            got,reached,el,msgs=await wait_mqtt_monitor(pc,mark,4096,15.0)
            extra_ble=c.take_data(); extra_uart=await asyncio.to_thread(uart.read_for,1.0)
        elif label=='m2b':
            pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
            got,reached,el=await wait_ble_monitor(c,4096,15.0)
            extra_uart=await asyncio.to_thread(uart.read_for,1.0)
            extra_up=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
        notifs=c.data_log_since(lm)
        nlen=[x['len'] for x in notifs]
        # For target MQTT/UART/BLE, check extras; for target MQTT need msg boundaries
        if label in ('u2m','b2m'):
            msgs=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
            extra_up=b''.join(m['payload'] for m in msgs[0:0]) # got already all
            up_lens=[len(m['payload']) for m in msgs]
            up_times=[round(m['t']-t0,4) for m in msgs]
            up_count=len(msgs)
        else:
            up_lens=[]; up_times=[]; up_count=0
        # unselected exit rules
        if label in ('u2b','m2b'):   # target BLE; UART/MQTT up should be empty
            extra_ok=(len(extra_uart)==0 and len(extra_up)==0)
        elif label in ('b2u','m2u'): # target UART; BLE/MQTT up empty
            extra_ok=(len(extra_ble)==0 and len(extra_up)==0)
        else:                         # target MQTT; BLE/UART empty
            extra_ok=(len(extra_ble)==0 and len(extra_uart)==0)
        ok=bool(got==p and len(got)==4096 and extra_ok and reached is not None and reached<=15.0)
        rec={'event':'round','direction':label,'src':src,'dst':dst,'round':r,'ok':ok,'route':list(route),'mtu':mtu,'ble_write_chunk':bchunk,
             'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),'first_diff':first_diff(p,got),
             'reached_s':reached,'elapsed_with_monitor_s':el,'extra_ble':len(extra_ble),'extra_uart':len(extra_uart),'extra_up':len(extra_up),
             'extra_ok':extra_ok,'notification_count':len(notifs),'notification_lens':nlen,'notification_total':sum(nlen),
             'mqtt_msg_count':up_count,'mqtt_msg_lens':up_lens,'mqtt_msg_times_s':up_times}
        EV.add(**rec); recs.append(rec); allok &= ok
        print('A',label,'R',r,'ok',ok,'got',len(got),'fd',rec['first_diff'],'reached',reached,'notifs',len(notifs),'up_msgs',up_count,'extra',len(extra_ble),len(extra_uart),len(extra_up),flush=True)
        if not ok:
            EV.add(event='first_failure',direction=label,round=r,record=rec)
            await set_routes_ble(c,2,5,2,'ROUND10_A_failure_restore',EV)
            raise RuntimeError(f'Stage A failed {label} round {r}')
        await asyncio.sleep(0.2)
    return {'direction':label,'src':src,'dst':dst,'route':list(route),'rounds':len(recs),'ok':bool(allok and len(recs)==rounds),'round_results':[r['ok'] for r in recs]}

async def main():
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='r10a')
    pc.connect(8); sub=pc.subscribe(UP_TOPIC,1,5)
    EV.add(event='custom_preflight',suback=sub)
    c=await open_session(); await check_identity(c,EV); sw=await ensure_custom(c); EV.add(event='custom_backend',**sw)
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    dirs=[('u2b','UART1','BLE',(2,0,0)),('b2u','BLE','UART1',(0,1,0)),('u2m','UART1','MQTT',(4,0,0)),
          ('m2u','MQTT','UART1',(0,0,1)),('b2m','BLE','MQTT',(0,4,0)),('m2b','MQTT','BLE',(0,0,2))]
    res=[]
    try:
        for label,src,dst,route in dirs:
            res.append(await run_direction(c,uart,pc,label,src,dst,route,3))
    finally:
        uart.close()
    try: await set_routes_ble(c,2,5,2,'ROUND10_A_restore_routes',EV)
    except Exception as e: EV.add(event='restore_route_error',error=str(e))
    ok=bool(len(res)==6 and all(x['ok'] for x in res))
    EV.add(event='summary',phase='A_sixdir_4096',overall_ok=ok,total_rounds=sum(x['rounds'] for x in res),total_target_bytes=18*4096,directions=res)
    print('SUMMARY',json.dumps({'overall_ok':ok,'total_rounds':sum(x['rounds'] for x in res),'directions':{x['direction']:x['ok'] for x in res}},ensure_ascii=False),flush=True)
    pc.close(); await c.close()
asyncio.run(main())
