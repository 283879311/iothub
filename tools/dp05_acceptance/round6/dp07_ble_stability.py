import asyncio, sys, json, time, os, collections
sys.path.insert(0, '/tmp/dp07-r6')
from r3lib import *
EV=Evidence('/tmp/dp07-r6/evidence/A10_ble_single_connection.jsonl', reset=True)
EXPECT='7c370682c'; EXPECT_DEV='IotHub-C8E4'; DUR=600.0
T0=None
async def ident(c,label):
    t0=time.monotonic()
    try:
        r=await c.v1('device.info',{},timeout=10,token=False)
        dt=round((time.monotonic()-t0)*1000,1)
        ok=bool(r.get('ok') and (r.get('data') or {}).get('build_sha')==EXPECT and (r.get('data') or {}).get('device_id')==EXPECT_DEV)
        rec={'event':'mgmt','label':label,'ok':ok,'latency_ms':dt,'t':round(time.monotonic()-T0,3) if T0 else None,'response':mask(r)}
    except Exception as e:
        dt=round((time.monotonic()-t0)*1000,1)
        rec={'event':'mgmt','label':label,'ok':False,'latency_ms':dt,'t':round(time.monotonic()-T0,3) if T0 else None,'error':f'{type(e).__name__}: {e}'}
    EV.add(**rec); print('MGMT',label,'ok',rec['ok'],'lat',rec['latency_ms'],'ms',flush=True)
    return rec
async def drain_until(c,n,timeout=20.0,tail=0.4):
    dl=time.monotonic()+timeout
    while time.monotonic()<dl and len(c.data_buf)<n and c.cli.is_connected:
        await asyncio.sleep(0.002)
    await asyncio.sleep(tail)
    return c.take_data()
async def send_4096(c,uart,label,concurrent_cmd=False):
    p=make_payload(4096,f'DP07|STAB|4096|{label}|',seed=f'dp07-stab4096-{label}')
    c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input)
    t0=time.monotonic()
    task=asyncio.create_task(asyncio.to_thread(uart.write,p))
    cmd=None
    if concurrent_cmd:
        await asyncio.sleep(0.05)
        cmd=await ident(c,'during_'+label)
    await task
    got=await drain_until(c,4096,20.0,0.4)
    el=time.monotonic()-t0
    notifs=c.data_log_since(lm)
    good=(got==p and len(got)==4096 and c.cli.is_connected)
    rec={'event':'sample4096','label':label,'ok':good,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),
         'first_diff':next((i for i,(a,b) in enumerate(zip(p,got)) if a!=b),None if len(p)==len(got) else min(len(p),len(got))),
         'elapsed_s':round(el,3),'t':round(t0-T0,3),'notif_count':len(notifs),'notif_total':sum(x['len'] for x in notifs),
         'concurrent_mgmt':concurrent_cmd,'cmd_ok':cmd['ok'] if cmd else None,'cmd_latency_ms':cmd['latency_ms'] if cmd else None}
    EV.add(**rec); print('SAMPLE4096',label,'ok',good,'len',len(got),'fd',rec['first_diff'],'notifs',len(notifs),'t',rec['t'],flush=True)
    return rec
def pack64(seq):
    return make_payload(64,f'DP07|STAB|64|{seq:04d}|',seed=f'dp07-stab64-{seq}')
async def main():
    global T0
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    c=await open_session()
    info0=await c.v1('device.info',{},timeout=10)
    st0=await c.v1('device.status',{},timeout=15)
    dp0=await get_datapipe(c)
    cfg0=await c.v1('config.get',{'domains':['uart','mqtt']},timeout=15)
    ok_start=bool(info0.get('ok') and (info0.get('data') or {}).get('build_sha')==EXPECT and dp0.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}
                    and (st0.get('data') or {}).get('mqtt',{}).get('connected') is True)
    EV.add(event='start',device_info=mask(info0),status={k:(st0.get('data') or {}).get(k) for k in ('uptime_ms','reset_reason','partition')},
           datapipe=dp0,uart=(cfg0.get('data') or {}).get('uart'),mqtt=mask((cfg0.get('data') or {}).get('mqtt') or {}),ok=ok_start)
    print('START ok',ok_start,'identity',(info0.get('data') or {}).get('build_sha'),'routes',dp0.get('saved'),flush=True)
    if not ok_start:
        await c.close(); uart.close(); return
    c.clear_data(); T0=time.monotonic()
    EV.add(event='session_zero',uptime_ms=(st0.get('data') or {}).get('uptime_ms'))
    # Phase 0: 60s silence / link stability
    while time.monotonic()<T0+60.0:
        if not c.cli.is_connected:
            EV.add(event='unexpected_disconnect',phase='0-60',t=round(time.monotonic()-T0,3)); print('DISCONNECT 0-60',flush=True); await c.close(); uart.close(); return
        await asyncio.sleep(0.5)
    r60=await ident(c,'t60_identity')
    if not r60['ok']:
        await c.close(); uart.close(); return
    first=await send_4096(c,uart,'t60_first')
    if not first['ok']:
        await c.close(); uart.close(); return
    # Phase 1: 61..300s, 64 B/s UART->BLE, no GATT commands
    lm=c.data_log_mark(); c.clear_data(); p1_start=time.monotonic(); samples=[]; seq=0; next_t=T0+61.0
    while next_t < T0+300.0:
        now=time.monotonic()
        if now>next_t+1.0: next_t=now
        if next_t>=T0+300.0: break
        if next_t>now: await asyncio.sleep(next_t-now)
        if not c.cli.is_connected:
            EV.add(event='unexpected_disconnect',phase='phase1',t=round(time.monotonic()-T0,3),seq=seq); print('DISCONNECT phase1',seq,flush=True); break
        s=pack64(seq); samples.append(s); await asyncio.to_thread(uart.write,s); seq+=1; next_t+=1.0
    p1_end=time.monotonic(); await asyncio.sleep(2.0)
    got_stream=c.take_data(); expected=b''.join(samples); notifs=c.data_log_since(lm)
    good_stream=(got_stream==expected); fd=next((i for i,(a,b) in enumerate(zip(expected,got_stream)) if a!=b),None if len(expected)==len(got_stream) else min(len(expected),len(got_stream)))
    p1={'event':'phase1_64B','ok':bool(good_stream and seq>0 and notifs and sum(x['len'] for x in notifs)==len(expected)),'samples_sent':seq,'sent_bytes':len(expected),'got_bytes':len(got_stream),
        'sent_sha256':sha256(expected),'got_sha256':sha256(got_stream),'first_diff':fd,'start_t':round(p1_start-T0,3),'end_t':round(p1_end-T0,3),'duration_s':round(p1_end-p1_start,3),
        'notif_count':len(notifs),'notif_total':sum(x['len'] for x in notifs),'notif_len_hist':dict(collections.Counter(str(x['len']) for x in notifs)),'gatt_cmd_count_during_phase1':0}
    EV.add(**p1); print('PHASE1',p1['ok'],'samples',seq,'sent',len(expected),'got',len(got_stream),'fd',fd,'notifs',len(notifs),'dur',p1['duration_s'],flush=True)
    if not p1['ok']:
        await c.close(); uart.close(); return
    # Phase 2: 300..600s identity every 60s, 4096 every 120s with concurrent mgmt
    p2_start=time.monotonic(); mgmt_recs=[]; sample_recs=[]; next_minute=T0+300.0
    while next_minute < T0+600.0:
        now=time.monotonic()
        if next_minute>now: await asyncio.sleep(next_minute-now)
        if not c.cli.is_connected:
            EV.add(event='unexpected_disconnect',phase='phase2',t=round(time.monotonic()-T0,3)); print('DISCONNECT phase2',flush=True); break
        m=int(round(next_minute-T0))
        if m in (360,480):
            sr=await send_4096(c,uart,f'min{m}',concurrent_cmd=True); sample_recs.append(sr)
        else:
            mg=await ident(c,f'min{m}'); mgmt_recs.append(mg)
            if not mg['ok']: break
        next_minute+=60.0
    p2_end=time.monotonic()
    EV.add(event='phase2_summary',start_t=round(p2_start-T0,3),end_t=round(p2_end-T0,3),duration_s=round(p2_end-p2_start,3),
           mgmt_ok=[r['ok'] for r in mgmt_recs],mgmt_max_latency_ms=max([r['latency_ms'] for r in mgmt_recs],default=0),
           samples=[{'label':r['label'],'ok':r['ok'],'got_len':r['got_len'],'first_diff':r['first_diff'],'cmd_ok':r['cmd_ok'],'cmd_latency_ms':r['cmd_latency_ms']} for r in sample_recs])
    while time.monotonic()<T0+600.0:
        if not c.cli.is_connected:
            EV.add(event='unexpected_disconnect',phase='wait600',t=round(time.monotonic()-T0,3)); print('DISCONNECT wait600',flush=True); break
        await asyncio.sleep(0.5)
    rfinal=await ident(c,'final_identity_600')
    final_sample=await send_4096(c,uart,'final_600')
    await asyncio.sleep(1.0); tail=c.take_data(); t_plan=time.monotonic()
    EV.add(event='planned_disconnect',t_zero_elapsed=round(t_plan-T0,3),final_ident_ok=rfinal['ok'],final_sample_ok=final_sample['ok'],final_tail_bytes=len(tail),connected_before_disconnect=c.cli.is_connected)
    print('PLANNED_DISCONNECT elapsed',round(t_plan-T0,3),'ident',rfinal['ok'],'sample',final_sample['ok'],'tail',len(tail),flush=True)
    try: await c.close()
    except Exception: pass
    await asyncio.sleep(1.0); uart.close()
    # post session verification new connection
    try:
        c2=await open_session(); c2.clear_data()
        pi=await c2.v1('device.info',{},timeout=10)
        pst=await c2.v1('device.status',{},timeout=10)
        pcfg=await c2.v1('config.get',{'domains':['mqtt','uart','datapipe','network']},timeout=20)
        prt=await get_uart_runtime(c2)
        pdp=await get_datapipe(c2)
        EV.add(event='post_session_verify',t_since_zero=round(time.monotonic()-T0,3),device_info=mask(pi),
               uptime_ms=(pst.get('data') or {}).get('uptime_ms'),reset_reason=(pst.get('data') or {}).get('reset_reason'),
               mqtt=mask((pcfg.get('data') or {}).get('mqtt') or {}),uart=(pcfg.get('data') or {}).get('uart'),datapipe=pdp,
               uart_runtime={k:prt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},
               mqtt_connected=((pst.get('data') or {}).get('mqtt') or {}).get('connected'))
        print('POST_VERIFY',(pi.get('data') or {}).get('build_sha'),'uptime',(pst.get('data') or {}).get('uptime_ms'),'mqtt',((pst.get('data') or {}).get('mqtt') or {}).get('connected'),flush=True)
        await c2.close()
    except Exception as e:
        EV.add(event='post_session_error',error=f'{type(e).__name__}: {e}')
        print('POST_ERROR',e,flush=True)
    EV.add(event='summary',expect_sha=EXPECT,initial_ok=r60['ok'],first4096_ok=first['ok'],phase1_ok=p1['ok'],final_ident_ok=rfinal['ok'],final_sample_ok=final_sample['ok'],long_duration_s=round(t_plan-T0,3))
asyncio.run(main())
