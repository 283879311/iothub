import asyncio,sys,json,time
sys.path.insert(0,'/tmp/dp06a-r4')
from r3lib import *
EV=Evidence('/tmp/dp06a-r4/evidence/r4_01b_ble_bidir.jsonl',reset=True)
async def fresh():
    c=await open_session(); await c.login(); return c
async def st_up(c):
    st=await c.v1('device.status',{},timeout=12); return (st.get('data') or {}).get('uptime_ms')
async def b2m(c,uart,pc,rounds=10):
    await set_routes(c,0,4,0,EV,'R4_BLE_B2M_route'); up0=await st_up(c)
    ok=True; rows=[]
    for r in range(rounds):
        p=make_payload(4096,f'R4B|B2M|{r:02d}|',seed=f'r4b2m2-{r}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); mark=pc.mark(); t0=time.time()
        await c.data_write(p,chunk=240,response=True)
        b,msgs=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,len(p),6.0,mark,0.2)
        await asyncio.sleep(0.2)
        allm=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]; ball=b''.join(m['payload'] for m in allm)
        extra_u=await asyncio.to_thread(uart.read_for,0.05)
        good=(ball==p and len(extra_u)==0)
        metas=[{'t':round(m['t']-t0,4),'len':len(m['payload']),'sha256':sha256(m['payload'])[:16],'mid':m.get('mid'),'dup':bool(m.get('dup')),'qos':m.get('qos'),'retain':bool(m.get('retain'))} for m in allm]
        rec={'phase':'BLE_B2M','round':r,'ok':good,'sent_len':len(p),'got_len':len(ball),'sent_sha256':sha256(p),'got_sha256':sha256(ball),
             'sub_gen':c.subscription_generation,'elapsed_s':round(time.time()-t0,3),'up_msg_count':len(allm),'up_msgs':metas,
             'tail_uart':len(extra_u),'extra_up_bytes':len(ball)-len(p)}
        EV.add(event='round',**rec); rows.append(rec); ok &= good
        if not good: print('FAIL B2M',r,len(ball)); break
        if r%2==0: print('B2M',r,'ok',len(ball),'s',rec['elapsed_s'])
    up1=await st_up(c); s={'event':'phase_summary','phase':'BLE_B2M','rounds_completed':len(rows),'ok':bool(ok and len(rows)==rounds),'uptime_start':up0,'uptime_end':up1}
    EV.add(**s); print('PHASE',s); return s
async def b2u(c,uart,pc,rounds=10):
    await set_routes(c,0,2,0,EV,'R4_BLE_B2U_route'); up0=await st_up(c)
    ok=True; rows=[]
    for r in range(rounds):
        p=make_payload(4096,f'R4B|B2U|{r:02d}|',seed=f'r4b2u2-{r}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); mark=pc.mark(); t0=time.time()
        await c.data_write(p,chunk=240,response=True)
        got=await asyncio.to_thread(uart.read_exact,len(p),5.0,0.05)
        await asyncio.sleep(0.2)
        extra=await asyncio.to_thread(uart.read_for,0.05)
        up=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        good=(got==p and len(got)==4096 and len(extra)==0 and len(up)==0)
        rec={'phase':'BLE_B2U','round':r,'ok':good,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),
             'first_diff':next((i for i,(a,b) in enumerate(zip(p,got)) if a!=b),None if len(p)==len(got) else min(len(p),len(got))),
             'sub_gen':c.subscription_generation,'elapsed_s':round(time.time()-t0,3),'tail_uart':len(extra),'extra_up':len(up)}
        EV.add(event='round',**rec); rows.append(rec); ok &= good
        if not good: print('FAIL B2U',r,len(got)); break
        if r%2==0: print('B2U',r,'ok',len(got),'s',rec['elapsed_s'])
    up1=await st_up(c); s={'event':'phase_summary','phase':'BLE_B2U','rounds_completed':len(rows),'ok':bool(ok and len(rows)==rounds),'uptime_start':up0,'uptime_end':up1}
    EV.add(**s); print('PHASE',s); return s
async def main():
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'),int(env('IOTHUB_CUSTOM_PORT','1883')),name='r4b2'); pc.connect(8); pc.subscribe(UP_TOPIC,1,5)
    c=await fresh(); res={'BLE_B2M':await b2m(c,uart,pc,10)}; await c.close()
    if res['BLE_B2M']['ok']:
        c=await fresh(); res['BLE_B2U']=await b2u(c,uart,pc,10); await set_routes(c,2,5,2,EV,'R4_BIDIR_restore_routes'); await c.close()
    EV.add(event='summary',phase='R4_BIDIR',results=res); print('SUMMARY',json.dumps(res,ensure_ascii=False)); uart.close(); pc.close()
asyncio.run(main())
