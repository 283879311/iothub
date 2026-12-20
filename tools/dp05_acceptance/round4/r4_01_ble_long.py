import asyncio,sys,json,time,os
sys.path.insert(0,'/tmp/dp06a-r4')
from r3lib import *
EV=Evidence('/tmp/dp06a-r4/evidence/r4_01_ble_long.jsonl',reset=True)
CONN={'gen':0}
async def fresh():
    c=await open_session(); await c.login(); CONN['gen']+=1
    return c, CONN['gen']

def notif_meta(c,lm,t0):
    out=[]; off=0
    for x in c.data_log_since(lm):
        out.append({'dt_ms':round((x['t']-t0)*1000,2),'len':x['len'],'offset':off,'sha256':sha256(x['data'])[:16],'sub_gen':x.get('sub_gen')})
        off+=x['len']
    return out,off

async def wait_ble(c,n,timeout=5.0,tail=0.25):
    dl=time.time()+timeout
    while time.time()<dl and len(c.data_buf)<n:
        await asyncio.sleep(0.002)
    await asyncio.sleep(tail)
    return c.take_data()

async def get_status(c):
    st=await c.v1('device.status',{},timeout=12); return st.get('data') or {}

async def phase_m2b(c,conn_gen,uart,pc,rounds=30):
    await set_routes(c,0,0,2,EV,'R4_F01_M2B_route')
    st=await get_status(c); mtu=(st.get('ble') or {}).get('mtu'); up0=st.get('uptime_ms')
    ok=True; rows=[]
    for r in range(rounds):
        p=make_payload(4096,f'R4|F01M2B|{r:02d}|',seed=f'r4f01m2b-{r}')
        await asyncio.to_thread(uart.flush_input); c.clear_data(); lm=c.data_log_mark(); mark=pc.mark(); t0=time.time()
        mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5); tpub=time.time()-t0
        with pc.lock:
            ack=[a for a in pc.publish_acks if a.get('mid')==mid]
        ack=ack[-1] if ack else None
        got=await wait_ble(c,4096,timeout=5.0,tail=0.25)
        el=time.time()-t0
        extra_u=await asyncio.to_thread(uart.read_for,0.05)
        up=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        notifs,logbytes=notif_meta(c,lm,t0)
        good=(got==p and len(got)==4096 and len(extra_u)==0 and len(up)==0)
        rec={'phase':'F01_M2B','round':r,'ok':good,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),
             'first_diff':next((i for i,(a,b) in enumerate(zip(p,got)) if a!=b),None if len(p)==len(got) else min(len(p),len(got))),
             'mtu':mtu,'conn_gen':conn_gen,'sub_gen':1,'pub_mid':mid,'pub_ack_rc':ack.get('rc') if ack else None,
             'elapsed_s':round(el,3),'notif_count':len(notifs),'notif_total':logbytes,'notifs':notifs,
             'tail_uart':len(extra_u),'extra_up':len(up)}
        EV.add(event='round',**rec); rows.append(rec); ok &= good
        if not good:
            open(f'/tmp/dp06a-r4/evidence/F01_M2B_fail_r{r:02d}_got.bin','wb').write(got)
            print('FAIL F01 M2B',r,rec['got_len'],rec['first_diff'],len(notifs)); break
        if r%5==0: print('F01 M2B',r,'ok',len(got),'notifs',len(notifs),'s',round(el,3))
    st=await get_status(c); up1=st.get('uptime_ms')
    summ={'event':'phase_summary','phase':'F01_M2B','rounds_requested':rounds,'rounds_completed':len(rows),'ok':bool(ok and len(rows)==rounds),
          'mtu':mtu,'conn_gen':conn_gen,'uptime_start':up0,'uptime_end':up1}
    EV.add(**summ); print('PHASE',json.dumps(summ)); return summ

async def phase_u2b(c,conn_gen,uart,pc,rounds=30):
    await set_routes(c,2,0,0,EV,'R4_F01_U2B_route')
    st=await get_status(c); mtu=(st.get('ble') or {}).get('mtu'); up0=st.get('uptime_ms')
    ok=True; rows=[]
    for r in range(rounds):
        p=make_payload(4096,f'R4|F01U2B|{r:02d}|',seed=f'r4f01u2b-{r}')
        await asyncio.to_thread(uart.flush_input); c.clear_data(); lm=c.data_log_mark(); mark=pc.mark(); t0=time.time()
        await asyncio.to_thread(uart.write,p); tw=time.time()-t0
        got=await wait_ble(c,4096,timeout=8.0,tail=0.25)
        el=time.time()-t0
        extra_u=await asyncio.to_thread(uart.read_for,0.05)
        up=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        notifs,logbytes=notif_meta(c,lm,t0)
        good=(got==p and len(got)==4096 and len(extra_u)==0 and len(up)==0)
        rec={'phase':'F01_U2B','round':r,'ok':good,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),
             'first_diff':next((i for i,(a,b) in enumerate(zip(p,got)) if a!=b),None if len(p)==len(got) else min(len(p),len(got))),
             'mtu':mtu,'conn_gen':conn_gen,'sub_gen':1,'uart_write_s':round(tw,3),'elapsed_s':round(el,3),
             'notif_count':len(notifs),'notif_total':logbytes,'notifs':notifs,'tail_uart':len(extra_u),'extra_up':len(up)}
        EV.add(event='round',**rec); rows.append(rec); ok &= good
        if not good:
            open(f'/tmp/dp06a-r4/evidence/F01_U2B_fail_r{r:02d}_got.bin','wb').write(got)
            print('FAIL F01 U2B',r,rec['got_len'],rec['first_diff'],len(notifs)); break
        if r%5==0: print('F01 U2B',r,'ok',len(got),'notifs',len(notifs),'s',round(el,3))
    st=await get_status(c); up1=st.get('uptime_ms')
    summ={'event':'phase_summary','phase':'F01_U2B','rounds_requested':rounds,'rounds_completed':len(rows),'ok':bool(ok and len(rows)==rounds),
          'mtu':mtu,'conn_gen':conn_gen,'uptime_start':up0,'uptime_end':up1}
    EV.add(**summ); print('PHASE',json.dumps(summ)); return summ

async def phase_b2m(c,conn_gen,uart,pc,rounds=10):
    await set_routes(c,0,4,0,EV,'R4_BLE_B2M_route')
    up0=(await get_status(c)).get('uptime_ms'); ok=True; rows=[]
    for r in range(rounds):
        p=make_payload(4096,f'R4|B2M|{r:02d}|',seed=f'r4b2m-{r}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); mark=pc.mark(); t0=time.time()
        await c.data_write(p,chunk=240,response=True)
        b,msgs=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,len(p),5.0,mark,0.2)
        await asyncio.sleep(0.3)
        allm=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]; ball=b''.join(m['payload'] for m in allm)
        extra_u=await asyncio.to_thread(uart.read_for,0.05)
        good=(ball==p and len(extra_u)==0)
        metas=[{'t':round(m['t']-t0,4),'len':len(m['payload']),'sha256':sha256(m['payload'])[:16],'mid':m.get('mid'),'dup':bool(m.get('dup')),'qos':m.get('qos'),'retain':bool(m.get('retain'))} for m in allm]
        rec={'phase':'BLE_B2M','round':r,'ok':good,'sent_len':len(p),'got_len':len(ball),'sent_sha256':sha256(p),'got_sha256':sha256(ball),
             'conn_gen':conn_gen,'sub_gen':c.subscription_generation,'elapsed_s':round(time.time()-t0,3),
             'up_msg_count':len(allm),'up_msgs':metas,'tail_uart':len(extra_u),'extra_up_bytes':len(ball)-len(p)}
        EV.add(event='round',**rec); rows.append(rec); ok &= good
        if not good: print('FAIL BLE B2M',r,len(ball)); break
    up1=(await get_status(c)).get('uptime_ms')
    summ={'event':'phase_summary','phase':'BLE_B2M','rounds_requested':rounds,'rounds_completed':len(rows),'ok':bool(ok and len(rows)==rounds),
          'conn_gen':conn_gen,'uptime_start':up0,'uptime_end':up1}
    EV.add(**summ); print('PHASE',json.dumps(summ)); return summ

async def phase_b2u(c,conn_gen,uart,pc,rounds=10):
    await set_routes(c,0,2,0,EV,'R4_BLE_B2U_route')
    up0=(await get_status(c)).get('uptime_ms'); ok=True; rows=[]
    for r in range(rounds):
        p=make_payload(4096,f'R4|B2U|{r:02d}|',seed=f'r4b2u-{r}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); mark=pc.mark(); t0=time.time()
        await c.data_write(p,chunk=240,response=True)
        got=await asyncio.to_thread(uart.read_exact,len(p),5.0,0.05)
        await asyncio.sleep(0.2)
        extra=await asyncio.to_thread(uart.read_for,0.05)
        up=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        good=(got==p and len(got)==4096 and len(extra)==0 and len(up)==0)
        rec={'phase':'BLE_B2U','round':r,'ok':good,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),
             'first_diff':next((i for i,(a,b) in enumerate(zip(p,got)) if a!=b),None if len(p)==len(got) else min(len(p),len(got))),
             'conn_gen':conn_gen,'sub_gen':c.subscription_generation,'elapsed_s':round(time.time()-t0,3),
             'tail_uart':len(extra),'extra_up':len(up)}
        EV.add(event='round',**rec); rows.append(rec); ok &= good
        if not good: print('FAIL BLE B2U',r,len(got)); break
    up1=(await get_status(c)).get('uptime_ms')
    summ={'event':'phase_summary','phase':'BLE_B2U','rounds_requested':rounds,'rounds_completed':len(rows),'ok':bool(ok and len(rows)==rounds),
          'conn_gen':conn_gen,'uptime_start':up0,'uptime_end':up1}
    EV.add(**summ); print('PHASE',json.dumps(summ)); return summ

async def main():
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'),int(env('IOTHUB_CUSTOM_PORT','1883')),name='r4ble'); pc.connect(8)
    pc.subscribe(UP_TOPIC,1,5); pc.subscribe(CUSTOM_RESP,1,5)
    res={}
    c,gen=await fresh()
    res['F01_M2B']=await phase_m2b(c,gen,uart,pc,30)
    await c.close()
    if res['F01_M2B']['ok']:
        c,gen=await fresh()
        res['F01_U2B']=await phase_u2b(c,gen,uart,pc,30)
        await c.close()
    else:
        res['F01_U2B']='SKIPPED_AFTER_FAILURE'
    if res.get('F01_U2B') and isinstance(res.get('F01_U2B'),dict) and res['F01_U2B'].get('ok'):
        c,gen=await fresh()
        res['BLE_B2M']=await phase_b2m(c,gen,uart,pc,10)
        await c.close()
    else:
        res['BLE_B2M']='SKIPPED'
    if isinstance(res.get('BLE_B2M'),dict) and res['BLE_B2M'].get('ok'):
        c,gen=await fresh()
        res['BLE_B2U']=await phase_b2u(c,gen,uart,pc,10)
        await c.close()
    else:
        res['BLE_B2U']='SKIPPED'
    EV.add(event='summary',phase='R4_F01_BLE_LONG',results=res,conn_gen=CONN['gen'])
    print('SUMMARY',json.dumps(res,ensure_ascii=False)); uart.close(); pc.close()
asyncio.run(main())
