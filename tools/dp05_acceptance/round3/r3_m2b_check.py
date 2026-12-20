import asyncio,sys,json,time
sys.path.insert(0,'/tmp/dp05-r3')
from r3lib import *
EV=Evidence('/tmp/dp05-r3/evidence/r3_m2b_check.jsonl',reset=True)
async def one(c,uart,pc,idx):
    p=make_payload(4096,f'R3M2B|CHK|R{idx}|',seed=f'r3m2bchk-{idx}')
    c.clear_data(); uart.flush_input(); mark=pc.mark()
    t0=time.time(); mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5); tpub=time.time()-t0
    got=await c.wait_data(4096,timeout=5.0,settle=0.12)
    el=time.time()-t0
    await asyncio.sleep(0.5)
    tail=c.take_data(); uextra=uart.read_for(0.05)
    up=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
    notif_lens=[len(x) for x in c.data_notifications]  # cleared by take_data? wait_data calls take_data clearing; tail has after
    ok=(got==p and len(tail)==0 and len(uextra)==0 and len(up)==0)
    rec={'round':idx,'ok':ok,'sent_len':len(p),'got_len':len(got),'pub_s':round(tpub,3),'elapsed_s':round(el,3),
         'sent_sha256':sha256(p),'got_sha256':sha256(got),'tail_ble':len(tail),'extra_uart':len(uextra),'extra_up':len(up),'pub_mid':mid}
    EV.add(event='m2b',**rec)
    print(json.dumps(rec,ensure_ascii=False))
    return ok
async def main():
    c=await open_session(); await c.login()
    await set_routes(c,0,0,2,EV,'M2B_CHECK')
    st=await c.v1('device.status',{},timeout=10); EV.add(event='uptime_start',uptime=st['data'].get('uptime_ms'))
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'),int(env('IOTHUB_CUSTOM_PORT')),name='r3m2bchk'); pc.connect(8); pc.subscribe(UP_TOPIC,1,5)
    res=[]
    for i in range(3):
        ok=await one(c,uart,pc,i); res.append(ok)
        if not ok: break
    st=await c.v1('device.status',{},timeout=10); EV.add(event='uptime_end',uptime=st['data'].get('uptime_ms'))
    await set_routes(c,2,5,2,EV,'RESTORE_ROUTES')
    print('RESULT',res)
    uart.close(); pc.close(); await c.close()
asyncio.run(main())
