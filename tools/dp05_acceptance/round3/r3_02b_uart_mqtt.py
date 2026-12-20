import asyncio, sys, json, time, os, serial, threading, hashlib
sys.path.insert(0,'/tmp/dp05-r3')
from r3lib import *
EV=Evidence('/tmp/dp05-r3/evidence/r3_02b_uart_mqtt.jsonl', reset=True)
RAWDIR='/tmp/dp05-r3/evidence/r3_02b_raw'; os.makedirs(RAWDIR, exist_ok=True)

class UartRx:
    def __init__(self, port, baud=115200):
        self.ser=serial.Serial(port, baudrate=baud, bytesize=8, parity=serial.PARITY_NONE, stopbits=1, timeout=0)
        self.lock=threading.Lock(); self.cv=threading.Condition(self.lock)
        self.buf=bytearray(); self.chunks=[]; self.running=True; self.t0=time.time()
        self.thr=threading.Thread(target=self._run,daemon=True); self.thr.start()
    def _run(self):
        while self.running:
            try:
                b=self.ser.read(4096)
            except Exception:
                break
            if b:
                with self.cv:
                    self.buf.extend(b); self.chunks.append((time.time(),len(b),len(self.buf)))
                    self.cv.notify_all()
            else:
                time.sleep(0.001)
    def clear(self):
        with self.cv:
            self.buf.clear(); self.chunks.clear(); self.cv.notify_all()
    def wait_n(self,n,timeout):
        dl=time.time()+timeout
        with self.cv:
            while len(self.buf)<n and time.time()<dl:
                self.cv.wait(min(0.05,max(0,dl-time.time())))
            return bytes(self.buf)
    def tail_after(self,settle=1.0):
        time.sleep(settle)
        with self.cv: return bytes(self.buf)
    def close(self):
        self.running=False
        try: self.ser.close()
        except Exception: pass

def diff_info(p,got):
    d=next((i for i,(a,b) in enumerate(zip(p,got)) if a!=b),min(len(p),len(got)))
    info={'first_diff':d,'sent_len':len(p),'got_len':len(got)}
    # try shift alignment
    for k in range(0,min(64,len(got))):
        if got[:min(32,len(got)-k)]==p[k:k+min(32,len(got)-k)]:
            info['prefix_matches_p_offset']=k; break
    info['match_exact_subseq']= (got in p)
    if got in p: info['subseq_offset']=p.find(got)
    elif p in got: info['p_offset_in_got']=got.find(p)
    return info

async def main():
    # set route MQTT->UART then close BLE for block
    c=await open_session(); await c.login()
    await set_routes(c,0,0,1,EV,'M2U_115200')
    st0=await c.v1('device.status',{},timeout=10); up0=st0['data'].get('uptime_ms')
    await c.close()
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'),int(env('IOTHUB_CUSTOM_PORT')),name='r3m2u'); pc.connect(8)
    rx=UartRx(env('IOTHUB_UART_PORT','/dev/ttyUSB1'),115200)
    ok=True; rows=[]
    for r in range(10):
        p=make_payload(4096,f'R3B|M2U|115200|R{r:02d}|',seed=f'r3bm2u-{r}')
        rx.clear(); mark=pc.mark(); t0=time.time()
        mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5); tpub=time.time()-t0
        got=rx.wait_n(4096,5.0)
        tgot=time.time()-t0
        allb=rx.tail_after(1.0)
        tail=allb[len(got):]
        upall=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
        good=(allb==p)
        rec={'dir':'MQTT->UART','round':r,'ok':good,'sent_len':len(p),'got_len':len(got),'all_len':len(allb),
             'sent_sha256':sha256(p),'got_sha256':sha256(got),'all_sha256':sha256(allb),
             'pub_s':round(tpub,3),'first_complete_s':round(tgot,3),'timeout_reached':tgot>=4.99,
             'tail_bytes':len(tail),'up_extra':len(upall),'pub_mid':mid}
        if not good:
            rec.update(diff_info(p,allb))
            open(f'{RAWDIR}/m2u_r{r:02d}_sent.bin','wb').write(p)
            open(f'{RAWDIR}/m2u_r{r:02d}_got.bin','wb').write(allb)
        EV.add(event='round',**rec); rows.append(rec); ok &= good
        if not good:
            print('FAIL M2U',r,rec)
            # continue? stop on failure per criteria
            break
    print('M2U 4096 115200:', 'PASS' if ok else 'FAIL', len(rows),'rounds')
    if ok:
        # save last raw for audit
        open(f'{RAWDIR}/m2u_last_sent.bin','wb').write(rows and lastp if False else b'')
    c=await open_session(); await c.login()
    st1=await c.v1('device.status',{},timeout=10)
    EV.add(event='uptime_window',label='M2U_115200_4096',uptime_start=up0,uptime_end=st1['data'].get('uptime_ms'))
    # U2M 10 rounds
    await set_routes(c,4,0,0,EV,'U2M_115200')
    st0=await c.v1('device.status',{},timeout=10); up0=st0['data'].get('uptime_ms')
    await c.close()
    rx.clear()
    ok2=True; rows2=[]
    for r in range(10):
        p=make_payload(4096,f'R3B|U2M|115200|R{r:02d}|',seed=f'r3bu2m-{r}')
        rx.clear(); mark=pc.mark(); t0=time.time()
        rx.ser.write(p); rx.ser.flush()
        b,msgs=await asyncio.to_thread(pc.wait_bytes, UP_TOPIC, len(p), 5.0, mark, 0.2)
        allmsgs=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        b_all=b''.join(m['payload'] for m in allmsgs)
        await asyncio.sleep(1.0)
        with rx.lock: ub=bytes(rx.buf)
        # wait for extra mqtt msgs during tail
        more=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        b_more=b''.join(m['payload'] for m in more)
        tgot=time.time()-t0
        metas=[{'t':round(m['t']-t0,4),'len':len(m['payload']),'mid':m.get('mid'),'dup':m.get('dup'),'qos':m.get('qos'),'retain':m.get('retain')} for m in more]
        good=(b_more==p and len(ub)==0)
        rec={'dir':'UART->MQTT','round':r,'ok':good,'sent_len':len(p),'got_len':len(b_more),
             'sent_sha256':sha256(p),'got_sha256':sha256(b_more),'elapsed_s':round(tgot,3),
             'tail_uart_bytes':len(ub),'up_msg_count':len(more),'up_msgs':metas,'extra_up_bytes':len(b_more)-len(p)}
        EV.add(event='round',**rec); rows2.append(rec); ok2 &= good
        if not good:
            print('FAIL U2M',r,rec); break
    print('U2M 4096 115200:', 'PASS' if ok2 else 'FAIL', len(rows2),'rounds')
    c=await open_session(); await c.login()
    st1=await c.v1('device.status',{},timeout=10)
    EV.add(event='uptime_window',label='U2M_115200_4096',uptime_start=up0,uptime_end=st1['data'].get('uptime_ms'))
    await set_routes(c,2,5,2,EV,'RESTORE_ROUTES')
    EV.add(event='summary',results={'M2U_115200_4096':bool(ok and len(rows)==10),'U2M_115200_4096':bool(ok2 and len(rows2)==10)})
    print('SUMMARY',json.dumps({'M2U':ok,'U2M':ok2}))
    await c.close(); rx.close(); pc.close()
asyncio.run(main())
