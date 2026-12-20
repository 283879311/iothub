import asyncio,sys,json,time
sys.path.insert(0,'/tmp/dp05-r3')
from r3lib import *
EV=Evidence('/tmp/dp05-r3/evidence/r3_07_e2.jsonl',reset=True)
SER='/tmp/dp05-r3/evidence/serial_round3.log'
EXPECT_SHA='350f3752c'

class Holder:
    def __init__(self,c): self.c=c; self.t0=time.time(); self.reconnects=0
    async def reconnect(self):
        try: await self.c.close()
        except Exception: pass
        self.c=await open_session(); self.t0=time.time(); self.reconnects+=1; return self.c
    async def maybe(self):
        if time.time()-self.t0>18.0 or not self.c.cli.is_connected: await self.reconnect()
        return self.c

async def snap(c):
    t0=time.time(); st=await c.v1('device.status',{},timeout=12)
    d=st.get('data',{}) or {}
    return {'latency_ms':round((time.time()-t0)*1000,1),'uptime_ms':d.get('uptime_ms'),'reset_reason':d.get('reset_reason'),
            'heap':d.get('heap'),'mqtt':{k:(d.get('mqtt') or {}).get(k) for k in ('connected','outbox','last_error')},
            'ble':{k:(d.get('ble') or {}).get(k) for k in ('connected','advertising','rx_age_ms','last_error')}}

async def snap_safe(c):
    try:
        r=await snap(c); r['ok']=True; return r
    except Exception as e:
        return {'ok':False,'error':f'{type(e).__name__}: {e}','latency_ms':None,'uptime_ms':None,'reset_reason':None,'heap':None,'mqtt':{},'ble':{}}

async def after_snap(c):
    r=await snap_safe(c)
    if not r.get('ok'):
        await asyncio.sleep(1.0)
        r=await snap_safe(c)
    return r

def drain_uart(uart,duration=4.0,idle=0.4):
    end=time.time()+duration; last=time.time(); out=bytearray()
    while time.time()<end:
        b=uart.ser.read(4096)
        if b:
            out.extend(b); last=time.time()
        elif time.time()-last>idle:
            break
        else:
            time.sleep(0.002)
    return bytes(out)

def wait_snapshot_after(ref_dev_ms,timeout=40):
    dl=time.time()+timeout
    while time.time()<dl:
        text=open(SER,encoding='utf-8',errors='ignore').read()
        snaps={p:{} for p in (0,1,2)}
        for s in parse_pipe_lines(text): snaps[s['port']]=s
        if all(snaps[p] for p in (0,1,2)) and min(snaps[p]['dev_ms'] for p in (0,1,2))>ref_dev_ms:
            return snaps
        time.sleep(0.5)
    return None

async def run_ble_pressure(holder,uart):
    c=await holder.maybe()
    await set_routes(c,0,1,0,EV,'E02_BLE_route')
    await asyncio.to_thread(uart.flush_input); c.clear_data()
    before=await snap_safe(c)
    chunks=[make_payload(200,f'E02B|C{i:02d}|',seed=f'e02b-{i}') for i in range(40)]
    t0=time.time(); werr=None; sent_chunks=0
    try:
        for ch in chunks:
            await c.cli.write_gatt_char(DATA_RX,ch,response=False); sent_chunks+=1
    except Exception as e: werr=f'{type(e).__name__}: {e}'
    send_elapsed=time.time()-t0; sent_bytes=sent_chunks*200
    during=await snap_safe(c)
    got=await asyncio.to_thread(drain_uart,uart,5.0,0.4)
    old_tail=await asyncio.to_thread(uart.read_for,0.3)
    p_rec=make_payload(256,'E02B|RECOVERY|',seed='e02b-rec')
    c.clear_data()
    await c.data_write(p_rec,chunk=240,response=True)
    got_rec=await asyncio.to_thread(uart.read_exact,256,3.0,0.05)
    tail_after=await asyncio.to_thread(uart.read_for,0.2)
    after=await after_snap(c)
    rec={'channel':'ble','route':[0,1,0],'sent_chunks':sent_chunks,'sent_bytes':sent_bytes,'send_elapsed_s':round(send_elapsed,3),
         'received_bytes':len(got),'difference_bytes':sent_bytes-len(got),'old_tail_bytes':len(old_tail),
         'recovery_ok':got_rec==p_rec,'recovery_len':len(got_rec),'tail_after_recovery':len(tail_after),
         'write_error':werr,'heap_before':before.get('heap'),'heap_during':during.get('heap'),'heap_after':after.get('heap'),
         'admin_during_ms':during.get('latency_ms'),'admin_during_ok':bool(during.get('ok',True)),'admin_during_error':during.get('error'),'admin_after_ms':after.get('latency_ms'),'admin_after_ok':bool(after.get('ok',True)),'admin_after_error':after.get('error'),
         'no_reboot':bool(before.get('uptime_ms') is not None and after.get('uptime_ms') is not None and after.get('uptime_ms')>before.get('uptime_ms')),
         'mqtt_connected_after':(after.get('mqtt') or {}).get('connected')}
    EV.add(event='E02',**rec); print('E02 BLE sent',sent_bytes,'recv',len(got),'diff',rec['difference_bytes'],'recovery',rec['recovery_ok'],'old_tail',len(old_tail),'err',werr,'admin',rec['admin_during_ms'],'during_ok',rec.get('admin_during_ok'),'err',rec.get('admin_during_error'),'after_ok',rec.get('admin_after_ok'),rec.get('admin_after_error'))
    return rec

async def run_uart_pressure(holder,uart):
    c=await holder.maybe()
    await set_routes(c,2,0,0,EV,'E02_UART_route')
    c.clear_data(); await asyncio.to_thread(uart.flush_input)
    before=await snap_safe(c)
    payload=make_payload(8192,'E02U|BURST|',seed='e02u')
    t0=time.time(); stask=asyncio.create_task(asyncio.to_thread(uart.write,payload))
    during=await snap_safe(c)
    await stask; send_elapsed=time.time()-t0
    # wait until BLE data stream idle
    end=time.time()+5.0; last=time.time(); last_len=len(c.data_buf)
    while time.time()<end:
        cur=len(c.data_buf)
        if cur!=last_len: last_len=cur; last=time.time()
        elif time.time()-last>0.35: break
        await asyncio.sleep(0.02)
    await asyncio.sleep(0.25)
    received=c.take_data()
    await asyncio.sleep(0.2)
    old_tail=c.take_data()
    p_rec=make_payload(256,'E02U|RECOVERY|',seed='e02u-rec')
    uart.write(p_rec)
    got_rec=await c.wait_data(256,timeout=3.0,settle=0.08)
    await asyncio.sleep(0.2); tail_after=c.take_data()
    after=await after_snap(c)
    rec={'channel':'uart','route':[2,0,0],'sent_bytes':len(payload),'send_elapsed_s':round(send_elapsed,3),
         'received_bytes':len(received),'difference_bytes':len(payload)-len(received),'old_tail_bytes':len(old_tail),
         'recovery_ok':got_rec==p_rec,'recovery_len':len(got_rec),'tail_after_recovery':len(tail_after),
         'heap_before':before.get('heap'),'heap_during':during.get('heap'),'heap_after':after.get('heap'),
         'admin_during_ms':during.get('latency_ms'),'admin_during_ok':bool(during.get('ok',True)),'admin_during_error':during.get('error'),'admin_after_ms':after.get('latency_ms'),'admin_after_ok':bool(after.get('ok',True)),'admin_after_error':after.get('error'),
         'no_reboot':bool(before.get('uptime_ms') is not None and after.get('uptime_ms') is not None and after.get('uptime_ms')>before.get('uptime_ms')),
         'mqtt_connected_after':(after.get('mqtt') or {}).get('connected')}
    EV.add(event='E02',**rec); print('E02 UART sent',len(payload),'recv',len(received),'diff',rec['difference_bytes'],'recovery',rec['recovery_ok'],'old_tail',len(old_tail),'admin',rec['admin_during_ms'],'during_ok',rec.get('admin_during_ok'),'err',rec.get('admin_during_error'),'after_ok',rec.get('admin_after_ok'),rec.get('admin_after_error'))
    return rec

async def run_mqtt_pressure(holder,uart,pc):
    c=await holder.maybe()
    await set_routes(c,0,0,1,EV,'E02_MQTT_route')
    await asyncio.to_thread(uart.flush_input); c.clear_data()
    before=await snap_safe(c)
    msgs=[make_payload(1024,f'E02M|M{i:02d}|',seed=f'e02m-{i}') for i in range(20)]
    t0=time.time(); infos=[]; rcs=[]
    for m in msgs:
        info=pc.client.publish(DOWN_TOPIC,m,qos=1,retain=False)
        infos.append(info); rcs.append(info.rc)
    during=await snap_safe(c)
    for info in infos:
        try: info.wait_for_publish(timeout=3)
        except Exception: pass
    await asyncio.sleep(0.5); send_elapsed=time.time()-t0
    got=await asyncio.to_thread(drain_uart,uart,5.0,0.4)
    old_tail=await asyncio.to_thread(uart.read_for,0.3)
    p_rec=make_payload(256,'E02M|RECOVERY|',seed='e02m-rec')
    pc.publish(DOWN_TOPIC,p_rec,qos=1,timeout=5)
    got_rec=await asyncio.to_thread(uart.read_exact,256,3.0,0.05)
    tail_after=await asyncio.to_thread(uart.read_for,0.2)
    after=await after_snap(c)
    rec={'channel':'mqtt','route':[0,0,1],'sent_bytes':sum(len(m) for m in msgs),'publish_rcs':rcs,
         'send_elapsed_s':round(send_elapsed,3),'received_bytes':len(got),'difference_bytes':sum(len(m) for m in msgs)-len(got),
         'old_tail_bytes':len(old_tail),'recovery_ok':got_rec==p_rec,'recovery_len':len(got_rec),'tail_after_recovery':len(tail_after),
         'heap_before':before.get('heap'),'heap_during':during.get('heap'),'heap_after':after.get('heap'),
         'admin_during_ms':during.get('latency_ms'),'admin_during_ok':bool(during.get('ok',True)),'admin_during_error':during.get('error'),'admin_after_ms':after.get('latency_ms'),'admin_after_ok':bool(after.get('ok',True)),'admin_after_error':after.get('error'),
         'no_reboot':bool(before.get('uptime_ms') is not None and after.get('uptime_ms') is not None and after.get('uptime_ms')>before.get('uptime_ms')),
         'mqtt_connected_after':(after.get('mqtt') or {}).get('connected')}
    EV.add(event='E02',**rec); print('E02 MQTT sent',rec['sent_bytes'],'recv',len(got),'diff',rec['difference_bytes'],'recovery',rec['recovery_ok'],'old_tail',len(old_tail),'admin',rec['admin_during_ms'],'during_ok',rec.get('admin_during_ok'),'err',rec.get('admin_during_error'),'after_ok',rec.get('admin_after_ok'),rec.get('admin_after_error'))
    return rec

async def run_combined(holder,uart,pc):
    c=await holder.maybe()
    await set_routes(c,4,0,1,EV,'E02_COMBINED_route')
    await asyncio.to_thread(uart.flush_input); c.clear_data()
    mark=pc.mark()
    before=await snap_safe(c)
    up_payload=make_payload(4096,'E02C|U2M|BURST|',seed='e02c-u')
    down_msgs=[make_payload(1024,f'E02C|M2U|M{i:02d}|',seed=f'e02c-m-{i}') for i in range(8)]
    t0=time.time()
    utask=asyncio.create_task(asyncio.to_thread(uart.write,up_payload))
    infos=[]
    for m in down_msgs:
        infos.append(pc.client.publish(DOWN_TOPIC,m,qos=1,retain=False))
    during=await snap_safe(c)
    await utask
    for info in infos:
        try: info.wait_for_publish(timeout=3)
        except Exception: pass
    await asyncio.sleep(0.5); send_elapsed=time.time()-t0
    got_down=await asyncio.to_thread(drain_uart,uart,5.0,0.4)
    old_tail_down=await asyncio.to_thread(uart.read_for,0.3)
    # wait for MQTT uplink to settle, collect old up bytes
    await asyncio.sleep(0.8)
    deadline=time.time()+5; last=time.time(); up_bytes_so_far=b''
    while time.time()<deadline:
        allm=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        b=b''.join(m['payload'] for m in allm)
        if len(b)!=len(up_bytes_so_far):
            up_bytes_so_far=b; last=time.time()
        elif time.time()-last>0.5: break
        await asyncio.sleep(0.05)
    old_up=up_bytes_so_far
    # alternating recovery: UART -> MQTT marker, then MQTT -> UART marker
    mark2=pc.mark()
    p_up=make_payload(256,'E02C|RECOVERY|U2M|',seed='e02c-ru')
    uart.write(p_up)
    b2,msgs2=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,len(p_up),3.0,mark2,0.2)
    await asyncio.sleep(0.3)
    allm2=[m for m in pc.since(mark2) if m['topic']==UP_TOPIC]
    b2all=b''.join(m['payload'] for m in allm2)
    up_rec_ok=(b2all==p_up)
    old_tail_up2=len(b2all)-len(p_up)
    # clear uart tail before downlink recovery
    await asyncio.to_thread(uart.flush_input)
    p_down=make_payload(256,'E02C|RECOVERY|M2U|',seed='e02c-rd')
    pc.publish(DOWN_TOPIC,p_down,qos=1,timeout=5)
    got_down_rec=await asyncio.to_thread(uart.read_exact,256,3.0,0.05)
    tail_down_rec=await asyncio.to_thread(uart.read_for,0.2)
    down_rec_ok=(got_down_rec==p_down and len(tail_down_rec)==0)
    after=await after_snap(c)
    dp=await get_datapipe(c)
    rec={'channel':'combined_uart_mqtt','route':[4,0,1],
         'u2m_sent_bytes':len(up_payload),'m2u_sent_bytes':sum(len(m) for m in down_msgs),
         'send_elapsed_s':round(send_elapsed,3),'m2u_received_bytes':len(got_down),'m2u_difference_bytes':sum(len(m) for m in down_msgs)-len(got_down),
         'u2m_received_bytes':len(old_up),'u2m_difference_bytes':len(up_payload)-len(old_up),
         'old_tail_down_bytes':len(old_tail_down),
         'up_recovery_ok':up_rec_ok,'up_recovery_len':len(b2all),'up_tail_after_recovery':old_tail_up2,
         'down_recovery_ok':down_rec_ok,'down_recovery_len':len(got_down_rec),
         'admin_during_ms':during.get('latency_ms'),'admin_during_ok':bool(during.get('ok',True)),'admin_during_error':during.get('error'),'admin_after_ms':after.get('latency_ms'),'admin_after_ok':bool(after.get('ok',True)),'admin_after_error':after.get('error'),
         'heap_before':before.get('heap'),'heap_during':during.get('heap'),'heap_after':after.get('heap'),
         'no_reboot':bool(before.get('uptime_ms') is not None and after.get('uptime_ms') is not None and after.get('uptime_ms')>before.get('uptime_ms')),
         'mqtt_connected_after':(after.get('mqtt') or {}).get('connected'),'route_after':dp}
    EV.add(event='E02',**rec); print('E02 COMBINED m2u',len(down_msgs)*1024,'->',len(got_down),'u2m',len(up_payload),'->',len(old_up),'recup',up_rec_ok,len(b2all),'recdown',down_rec_ok,len(got_down_rec),'admin',rec['admin_during_ms'],'during_ok',rec.get('admin_during_ok'),'err',rec.get('admin_during_error'),'after_ok',rec.get('admin_after_ok'),rec.get('admin_after_error'))
    return rec

async def main():
    holder=Holder(await open_session())
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'),int(env('IOTHUB_CUSTOM_PORT')),name='r3e2'); pc.connect(8)
    pc.subscribe(UP_TOPIC,1,5); pc.subscribe(CUSTOM_RESP,1,5)
    text=open(SER,encoding='utf-8',errors='ignore').read(); base=latest_pipe_snapshots(text)
    EV.add(event='baseline_snapshot',snapshots=base)
    res=[]
    res.append(await run_ble_pressure(holder,uart))
    res.append(await run_uart_pressure(holder,uart))
    res.append(await run_mqtt_pressure(holder,uart,pc))
    res.append(await run_combined(holder,uart,pc))
    c=await holder.maybe()
    try:
        c=await holder.maybe()
        info=await c.v1('device.info',{},timeout=10)
        admin_after_ok=bool(info.get('ok') and (info.get('data') or {}).get('build_sha')==EXPECT_SHA)
    except Exception as e:
        admin_after_ok=False; info={'error':f'{type(e).__name__}: {e}'}
    try:
        c=await holder.maybe()
        st=await c.v1('device.status',{},timeout=10); up_end=st['data'].get('uptime_ms')
    except Exception as e:
        st={'error':str(e)}; up_end=None
    try:
        c=await holder.maybe()
        await set_routes(c,2,5,2,EV,'E02_restore_routes')
    except Exception as e:
        EV.add(event='restore_routes_error',error=f'{type(e).__name__}: {e}')
    try: await c.close()
    except Exception: pass
    uart.close(); pc.close()
    after=wait_snapshot_after(up_end,timeout=40)
    delta=None
    if base and after:
        delta={}
        for p in (0,1,2):
            b=base.get(p); a=after.get(p)
            if b and a:
                delta[str(p)]={k:a[k]-b[k] for k in ('rx','peak','overrun','tx','drop','busy_timeout')}
                delta[str(p)]['raw']=a
    summary={'event':'E02_summary','results':[{'channel':r['channel'],'recovery_ok':r.get('recovery_ok',r.get('up_recovery_ok') and r.get('down_recovery_ok')),
              'admin_during_ms':r.get('admin_during_ms'),'admin_during_ok':r.get('admin_during_ok'),'admin_during_error':r.get('admin_during_error'),'admin_after_ok':r.get('admin_after_ok'),'no_reboot':r.get('no_reboot'),
              'sent_down':r.get('sent_bytes',r.get('m2u_sent_bytes')),
              'sent_up':r.get('u2m_sent_bytes'),'diff_down':r.get('difference_bytes',r.get('m2u_difference_bytes')),
              'diff_up':r.get('u2m_difference_bytes')} for r in res],
            'admin_after_ok':admin_after_ok,'ble_reconnects':holder.reconnects,'uptime_end':up_end,
            'baseline_snapshot':base,'after_snapshot':after,'pipe_delta':delta}
    EV.add(**summary)
    print('E02_SUMMARY',json.dumps({'results':summary['results'],'admin_after_ok':admin_after_ok,'pipe_delta':delta},ensure_ascii=False))
asyncio.run(main())
