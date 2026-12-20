import asyncio, sys, json, time, os
sys.path.insert(0,'/tmp/dp05-r3')
from r3lib import *
EV=Evidence('/tmp/dp05-r3/evidence/r3_02_4096.jsonl', reset=True)
class Holder:
    def __init__(self,c): self.c=c; self.t0=time.time(); self.reconnects=0
    async def reconnect(self):
        try: await self.c.close()
        except Exception: pass
        self.c=await open_session(); self.t0=time.time(); self.reconnects+=1; return self.c
    async def maybe(self):
        if time.time()-self.t0>20: await self.reconnect()
        return self.c

def wait_ack(pc, mid, timeout=2.0):
    dl=time.time()+timeout
    while time.time()<dl:
        with pc.lock: acks=[a for a in pc.publish_acks if a.get('mid')==mid]
        if acks: return acks[-1]
        time.sleep(0.01)
    return None

async def m2u_round(c, uart, pc, p, timeout=5.0, tail=1.0):
    uart.flush_input(); c.clear_data(); mark=pc.mark(); mack=len(pc.publish_acks)
    t0=time.time()
    mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
    ack=wait_ack(pc,mid,2)
    got=uart.read_exact(len(p),timeout=timeout,settle=0.05)
    recv_elapsed=time.time()-t0
    await asyncio.sleep(tail)
    tail_u=uart.read_for(0.05)
    tail_b=c.take_data()
    tail_m=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
    tail_up=b''.join(m['payload'] for m in tail_m)
    ok=(got==p and len(tail_u)==0 and len(tail_b)==0 and len(tail_up)==0)
    rec={'direction':'MQTT->UART','size':len(p),'ok':ok,'sent_len':len(p),'got_len':len(got),
         'sent_sha256':sha256(p),'got_sha256':sha256(got),
         'pub_mid':mid,'pub_ack_rc':ack.get('rc') if ack else None,'pub_ack_time':ack.get('t') if ack else None,
         'recv_elapsed_s':round(recv_elapsed,3),'tail_window_s':tail,
         'tail_uart_bytes':len(tail_u),'tail_ble_bytes':len(tail_b),'tail_up_bytes':len(tail_up),'tail_up_msgs':len(tail_m)}
    if not ok:
        d=next((i for i,(a,b) in enumerate(zip(p,got)) if a!=b),min(len(p),len(got)))
        rec['first_diff']=d
    return ok,rec

async def u2m_round(c, uart, pc, p, timeout=5.0, tail=1.0):
    uart.flush_input(); c.clear_data(); mark=pc.mark()
    t0=time.time()
    uart.write(p)
    b,msgs=await asyncio.to_thread(pc.wait_bytes, UP_TOPIC, len(p), timeout, mark, 0.2)
    recv_elapsed=time.time()-t0
    await asyncio.sleep(tail)
    allmsgs=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
    b_all=b''.join(m['payload'] for m in allmsgs)
    tail_b=c.take_data()
    tail_u=uart.read_for(0.05)
    # expected stream prefix exactly equals p and no extra bytes
    ok=(b_all==p and len(tail_b)==0 and len(tail_u)==0)
    metas=[{'t':round(m['t']-t0,4),'len':len(m['payload']),'sha256':sha256(m['payload'])[:16],
            'mid':m.get('mid'),'dup':m.get('dup'),'qos':m.get('qos'),'retain':m.get('retain')} for m in allmsgs]
    rec={'direction':'UART->MQTT','size':len(p),'ok':ok,'sent_len':len(p),'got_len':len(b_all),
         'sent_sha256':sha256(p),'got_sha256':sha256(b_all),'recv_elapsed_s':round(recv_elapsed,3),
         'tail_window_s':tail,'tail_ble_bytes':len(tail_b),'tail_uart_bytes':len(tail_u),
         'up_msg_count':len(allmsgs),'up_msgs':metas,
         'tail_bytes':len(b_all)-len(p)}
    if not ok:
        d=next((i for i,(a,b2) in enumerate(zip(p,b_all)) if a!=b2),min(len(p),len(b_all)))
        rec['first_diff']=d
    return ok,rec

async def m2b_round(c, uart, pc, p, timeout=5.0, tail=0.8):
    c.clear_data(); uart.flush_input(); mark=pc.mark()
    t0=time.time(); mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5); ack=wait_ack(pc,mid,2)
    got=await c.wait_data(len(p),timeout=timeout,settle=0.08)
    recv_elapsed=time.time()-t0
    await asyncio.sleep(tail)
    tail_b=c.take_data(); tail_u=uart.read_for(0.05)
    tail_up=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
    ok=(got==p and len(tail_b)==0 and len(tail_u)==0 and len(tail_up)==0)
    rec={'direction':'MQTT->BLE','size':len(p),'ok':ok,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),
         'pub_mid':mid,'pub_ack_rc':ack.get('rc') if ack else None,'recv_elapsed_s':round(recv_elapsed,3),
         'tail_ble_bytes':len(tail_b),'tail_uart_bytes':len(tail_u),'tail_up_bytes':len(tail_up)}
    return ok,rec

async def b2m_round(c, uart, pc, p, timeout=5.0, tail=0.8):
    c.clear_data(); uart.flush_input(); mark=pc.mark(); t0=time.time()
    await c.data_write(p, chunk=240, response=True)
    b,msgs=await asyncio.to_thread(pc.wait_bytes, UP_TOPIC, len(p), timeout, mark, 0.2)
    recv_elapsed=time.time()-t0
    await asyncio.sleep(tail)
    allmsgs=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
    b_all=b''.join(m['payload'] for m in allmsgs)
    tail_b=c.take_data(); tail_u=uart.read_for(0.05)
    ok=(b_all==p and len(tail_b)==0 and len(tail_u)==0)
    metas=[{'t':round(m['t']-t0,4),'len':len(m['payload']),'mid':m.get('mid'),'dup':m.get('dup'),'qos':m.get('qos'),'retain':m.get('retain')} for m in allmsgs]
    rec={'direction':'BLE->MQTT','size':len(p),'ok':ok,'sent_len':len(p),'got_len':len(b_all),'sent_sha256':sha256(p),'got_sha256':sha256(b_all),
         'recv_elapsed_s':round(recv_elapsed,3),'tail_ble_bytes':len(tail_b),'tail_uart_bytes':len(tail_u),'up_msg_count':len(allmsgs),'up_msgs':metas,'tail_bytes':len(b_all)-len(p)}
    return ok,rec

async def main():
    holder=Holder(await open_session())
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'), int(env('IOTHUB_CUSTOM_PORT','1883')), name='r3pc')
    pc.connect(8); pc.subscribe(UP_TOPIC,1,5); pc.subscribe(CUSTOM_RESP,1,5)
    res={}
    # 115200 MQTT -> UART 4096 x10
    c=await holder.reconnect(); await set_routes(c,0,0,1,EV,'R3_M2U_115200')
    st0=await c.v1('device.status',{},timeout=10); uptime0=st0['data'].get('uptime_ms')
    await c.close(); holder.c=c  # drop BLE during long UART/MQTT block (avoid D3 40s timeout)
    ok=True; rows=[]
    for r in range(10):
        p=make_payload(4096,f'R3|M2U|115200|R{r:02d}|',seed=f'r3m2u115200-{r}')
        good,rec=await m2u_round(holder.c if holder.c.cli.is_connected else c, uart, pc, p, timeout=5.0, tail=1.0)
        rec['round']=r; EV.add(event='round',**rec); rows.append(rec); ok &= good
        if not good: print('FAIL M2U',r,rec); break
    print('115200 MQTT->UART 4096:', 'PASS' if ok else 'FAIL', len(rows),'rounds')
    res['M2U_115200_4096']=bool(ok and len(rows)==10)
    # reconnect for status/route
    c=await holder.reconnect()
    st1=await c.v1('device.status',{},timeout=10); uptime1=st1['data'].get('uptime_ms')
    EV.add(event='uptime_window',label='115200_M2U_4096',uptime_start=uptime0,uptime_end=uptime1)
    # 115200 UART -> MQTT 4096 x10
    await set_routes(c,4,0,0,EV,'R3_U2M_115200')
    st0=await c.v1('device.status',{},timeout=10); uptime0=st0['data'].get('uptime_ms')
    await c.close(); holder.c=c
    ok=True; rows=[]
    for r in range(10):
        p=make_payload(4096,f'R3|U2M|115200|R{r:02d}|',seed=f'r3u2m115200-{r}')
        good,rec=await u2m_round(c, uart, pc, p, timeout=5.0, tail=1.0)
        rec['round']=r; EV.add(event='round',**rec); rows.append(rec); ok &= good
        if not good: print('FAIL U2M',r,rec); break
    print('115200 UART->MQTT 4096:', 'PASS' if ok else 'FAIL', len(rows),'rounds')
    res['U2M_115200_4096']=bool(ok and len(rows)==10)
    c=await holder.reconnect(); st1=await c.v1('device.status',{},timeout=10)
    EV.add(event='uptime_window',label='115200_U2M_4096',uptime_start=uptime0,uptime_end=st1['data'].get('uptime_ms'))
    # MQTT -> BLE 4096 x3
    await set_routes(c,0,0,2,EV,'R3_M2B_4096')
    ok=True; rows=[]
    for r in range(3):
        p=make_payload(4096,f'R3|M2B|4096|R{r:02d}|',seed=f'r3m2b-{r}')
        good,rec=await m2b_round(c, uart, pc, p, timeout=5.0, tail=0.8)
        rec['round']=r; EV.add(event='round',**rec); rows.append(rec); ok &= good
        if not good: print('FAIL M2B',r,rec); break
    print('MQTT->BLE 4096:', 'PASS' if ok else 'FAIL', len(rows),'rounds')
    res['M2B_4096']=bool(ok and len(rows)==3)
    # BLE -> MQTT 4096 x3
    await set_routes(c,0,4,0,EV,'R3_B2M_4096')
    ok=True; rows=[]
    for r in range(3):
        p=make_payload(4096,f'R3|B2M|4096|R{r:02d}|',seed=f'r3b2m-{r}')
        good,rec=await b2m_round(c, uart, pc, p, timeout=5.0, tail=0.8)
        rec['round']=r; EV.add(event='round',**rec); rows.append(rec); ok &= good
        if not good: print('FAIL B2M',r,rec); break
    print('BLE->MQTT 4096:', 'PASS' if ok else 'FAIL', len(rows),'rounds')
    res['B2M_4096']=bool(ok and len(rows)==3)
    await set_routes(c,2,5,2,EV,'R3_data_restore_routes')
    res['ble_reconnects']=holder.reconnects
    EV.add(event='summary',phase='R3_4096_115200',results=res)
    print('SUMMARY',json.dumps(res))
    uart.close(); pc.close()
    try: await c.close()
    except Exception: pass
asyncio.run(main())
