import asyncio,sys,json,time
sys.path.insert(0,'/tmp/dp06a-r4')
from r3lib import *
EV=Evidence('/tmp/dp06a-r4/evidence/r4_02b_f06_unsub.jsonl',reset=True)
SER='/tmp/dp06a-r4/evidence/serial_round4.log'
def new_serial_since(size):
    try:
        with open(SER,'rb') as f:
            f.seek(size); return f.read().decode('utf-8','ignore').replace('\r','')
    except Exception: return ''
def wait_serial_substr(start,sub,timeout=3.0):
    dl=time.time()+timeout
    while time.time()<dl:
        t=new_serial_since(start)
        if sub in t: return t,round(time.time(),3)
        time.sleep(0.01)
    return new_serial_since(start),None
async def main():
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'),int(env('IOTHUB_CUSTOM_PORT','1883')),name='r4f06u2'); pc.connect(8); pc.subscribe(UP_TOPIC,1,5)
    c=await open_session(); await c.login(); await set_routes(c,0,0,2,EV,'R4_F06_UNSUB2_route')
    st=await c.v1('device.status',{},timeout=10); up0=(st.get('data') or {}).get('uptime_ms')
    res=[]; allok=True
    for tr in range(3):
        p=make_payload(4096,f'R4B|F06UNSUB|T{tr}|',seed=f'r4f06u2-{tr}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); mark=pc.mark(); t0=time.time()
        pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
        while time.time()-t0<2 and len(c.data_buf)<256: await asyncio.sleep(0.001)
        pre=bytes(c.data_buf); pre_len=len(pre)
        sz=os.path.getsize(SER) if os.path.exists(SER) else 0
        await c.cli.stop_notify(DATA_TX); c.subscription_generation+=1; gen_unsub=c.subscription_generation
        txt,when_off=wait_serial_substr(sz,'data TX subscribe off')
        await asyncio.sleep(0.4)
        during_unsub=c.take_data()
        await asyncio.sleep(0.3)
        pre_on_tail=c.take_data()
        sz2=os.path.getsize(SER) if os.path.exists(SER) else 0
        await c.cli.start_notify(DATA_TX,c._on_data); c.subscription_generation+=1; gen_resub=c.subscription_generation
        txt_on,when_on=wait_serial_substr(sz2,'data TX subscribe on')
        await asyncio.sleep(0.6)
        after_resub_early=c.take_data()
        await asyncio.sleep(0.6)
        after_resub_quiet=c.take_data()
        # verify offsets of any received old bytes
        def off_info(b):
            if not b: return None
            if b in p: return {'offset':p.find(b),'len':len(b),'sha256':sha256(b)}
            # find first chunk offset
            for k in range(0,len(p)-8):
                if p[k:k+8]==b[:8]: return {'offset':k,'len':len(b),'sha256':sha256(b),'contiguous':p[k:k+len(b)]==b}
            return {'offset':None,'len':len(b),'sha256':sha256(b)}
        p2=make_payload(128,f'R4B|F06UNSUBNEW|T{tr}|',seed=f'r4f06u2new-{tr}')
        pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
        dl=time.time()+3
        while time.time()<dl and len(c.data_buf)<128: await asyncio.sleep(0.001)
        await asyncio.sleep(0.2); got=c.take_data()
        # check serial between on and now for data notify count (handle=5)
        sz3=sz2; ser_after=new_serial_since(sz3)
        ok=bool(pre_len>=253 and len(after_resub_quiet)==0 and got==p2 and len(got)==128)
        rec={'scenario':'F06_UNSUB_RESUB_R2','trial':tr,'ok':ok,'pre_len':pre_len,'port':'/dev/ttyUSB1',
             'gen_unsub':gen_unsub,'gen_resub':gen_resub,
             'during_unsub_len':len(during_unsub),'during_unsub_off':off_info(during_unsub),
             'pre_on_tail_len':len(pre_on_tail),'pre_on_tail_off':off_info(pre_on_tail),
             'after_resub_early_len':len(after_resub_early),'after_resub_early_off':off_info(after_resub_early),
             'after_resub_quiet_len':len(after_resub_quiet),'after_resub_quiet_off':off_info(after_resub_quiet),
             'new_len':len(got),'new_ok':got==p2,'tail_after_new':len(got)-128,
             'serial_after_resub_data_notified':ser_after.count('att_handle=5')}
        EV.add(event='f06_unsub',**rec); res.append(rec); allok &= ok
        print('F06_UNSUB_R2',tr,'ok',ok,'pre',pre_len,'early',len(after_resub_early),'quiet',len(after_resub_quiet),'new',len(got),got==p2,'early_off',off_info(after_resub_early))
        await asyncio.sleep(0.15); c.clear_data(); await asyncio.to_thread(uart.flush_input)
    st=await c.v1('device.status',{},timeout=10); up1=(st.get('data') or {}).get('uptime_ms')
    await set_routes(c,2,5,2,EV,'R4_F06_UNSUB2_restore'); await c.close(); uart.close(); pc.close()
    EV.add(event='summary',scenario='F06_UNSUB_RESUB_R2',results=[r['ok'] for r in res],ok=bool(allok and len(res)==3),uptime_start=up0,uptime_end=up1)
    print('SUMMARY',json.dumps({'ok':bool(allok and len(res)==3),'trials':[r['ok'] for r in res],'early_lens':[r['after_resub_early_len'] for r in res],'quiet_lens':[r['after_resub_quiet_len'] for r in res],'new_ok':[r['new_ok'] for r in res]}))
asyncio.run(main())
