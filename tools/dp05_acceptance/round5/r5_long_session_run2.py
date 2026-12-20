import asyncio,sys,json,time,os,struct,hashlib,collections
sys.path.insert(0,'/tmp/dp06b-r5')
from r3lib import *
EV=Evidence('/tmp/dp06b-r5/evidence/r5_long_session_run2.jsonl',reset=True)
EXPECT='15930a89a'
NOTIF_FILE='/tmp/dp06b-r5/evidence/r5_long_phase1_notifications_run2.jsonl'
TAIL=0.6
async def ident(c,label):
    t0=time.monotonic()
    try:
        r=await c.v1('device.info',{},timeout=10,token=False)
        dt=round((time.monotonic()-t0)*1000,1)
        ok=bool(r.get('ok') and (r.get('data') or {}).get('build_sha')==EXPECT and (r.get('data') or {}).get('device_id')=='IotHub-C8E4')
        rec={'event':'mgmt','label':label,'ok':ok,'latency_ms':dt,'write_status':'ok','response':r,'t':round(time.monotonic()-T0,3) if T0 else None}
    except Exception as e:
        dt=round((time.monotonic()-t0)*1000,1)
        rec={'event':'mgmt','label':label,'ok':False,'latency_ms':dt,'write_status':'error','error':f'{type(e).__name__}: {e}','t':round(time.monotonic()-T0,3) if T0 else None}
    EV.add(**rec); print('MGMT',label,'ok',rec['ok'],'lat',rec['latency_ms'],'ms')
    return rec
def notif_brief(c,lm,tref):
    out=[]; off=0
    for x in c.data_log_since(lm):
        out.append({'dt_ms':round((x['t']-tref)*1000,1),'len':x['len'],'offset':off,'sha16':sha256(x['data'])[:16]})
        off+=x['len']
    return out,off
async def drain_until(c,n,timeout=20.0,tail=TAIL):
    dl=time.monotonic()+timeout
    while time.monotonic()<dl and len(c.data_buf)<n and c.cli.is_connected:
        await asyncio.sleep(0.002)
    await asyncio.sleep(tail)
    return c.take_data()
def pack64(seq):
    tag=f'R5L|64|{seq:04d}|'.encode()
    body=make_payload(64,f'R5L|64|{seq:04d}|',seed=f'r5long64-{seq}')
    return body
async def send_4096(c,uart,label,concurrent_cmd=False):
    p=make_payload(4096,f'R5L|4096|{label}|',seed=f'r5long4096-{label}')
    c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input)
    t0=time.monotonic()
    task=asyncio.create_task(asyncio.to_thread(uart.write,p))
    cmd=None
    if concurrent_cmd:
        await asyncio.sleep(0.05)
        cmd=await ident(c,'during_send_'+label)
    await task; tw=time.monotonic()-t0
    got=await drain_until(c,4096,20.0,TAIL)
    el=time.monotonic()-t0
    notifs,nbytes=notif_brief(c,lm,t0)
    good=(got==p and len(got)==4096 and c.cli.is_connected)
    rec={'event':'sample4096','label':label,'ok':good,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),
         'first_diff':next((i for i,(a,b) in enumerate(zip(p,got)) if a!=b),None if len(p)==len(got) else min(len(p),len(got))),
         'uart_write_s':round(tw,3),'elapsed_s':round(el,3),'t':round(t0-T0,3),'notif_count':len(notifs),'notif_total':nbytes,
         'concurrent_mgmt':concurrent_cmd,'cmd_ok':cmd['ok'] if cmd else None,'cmd_latency_ms':cmd['latency_ms'] if cmd else None}
    EV.add(**rec); print('SAMPLE4096',label,'ok',good,'len',len(got),'first_diff',rec['first_diff'],'notifs',len(notifs),'t',rec['t'])
    return rec
async def main():
    global T0
    T0=None
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    host={'event':'host_start','ts':time.strftime('%Y-%m-%dT%H:%M:%S%z'),'t_connect_mono':time.monotonic(),'pid':os.getpid()}
    EV.add(**host)
    t_conn=time.monotonic()
    c=await open_session()  # includes login + notifications
    c.clear_data(); lm=c.data_log_mark()
    r0=await ident(c,'initial_identity')
    T0=time.monotonic()
    EV.add(event='session_zero',t_zero_mono=T0,t_connect_mono=t_conn,t_zero_after_connect_s=round(T0-t_conn,3),initial_ok=bool(r0['ok']))
    if not r0['ok']:
        print('INITIAL IDENTITY FAIL'); await c.close(); uart.close(); return
    # Phase 0-60s: silence; check local connected state only
    while time.monotonic()<T0+60.0:
        if not c.cli.is_connected:
            EV.add(event='unexpected_disconnect',phase='0-60',t=round(time.monotonic()-T0,3),host_side='is_connected false')
            print('DISCONNECT in 0-60'); await c.close(); uart.close(); return
        await asyncio.sleep(0.5)
    # t=60: identity + first 4096 sample
    r60=await ident(c,'t60_identity')
    first2=await send_4096(c,uart,'t60_first')
    # Phase 1: 60-660s, 64 B/s UART->BLE, no GATT commands after t=60 identity
    lm=c.data_log_mark(); c.clear_data()
    p1_start=time.monotonic()
    samples=[]; sample_meta=[]
    # start sending at next integer second after first2
    next_t=T0+61.0
    seq=0
    while next_t < T0+660.0:
        now=time.monotonic()
        if now>next_t+1.0: next_t=now
        if next_t>=T0+660.0: break
        if next_t>now: await asyncio.sleep(next_t-now)
        if not c.cli.is_connected:
            EV.add(event='unexpected_disconnect',phase='phase1',t=round(time.monotonic()-T0,3),seq=seq); print('DISCONNECT phase1',seq); break
        s=pack64(seq); samples.append(s)
        await asyncio.to_thread(uart.write,s)
        sample_meta.append({'seq':seq,'sha256':sha256(s),'t':round(time.monotonic()-T0,3)})
        seq+=1; next_t+=1.0
    p1_end=time.monotonic()
    await asyncio.sleep(2.0)
    got_stream=c.take_data()
    expected=b''.join(samples)
    notifs,nbytes=notif_brief(c,lm,p1_start)
    good_stream=(got_stream==expected)
    fd=next((i for i,(a,b) in enumerate(zip(expected,got_stream)) if a!=b),None if len(expected)==len(got_stream) else min(len(expected),len(got_stream)))
    # write notification details
    with open(NOTIF_FILE,'w') as f:
        for n in notifs:
            f.write(json.dumps({'phase':'1-11min','t_rel_s':round(n['dt_ms']/1000,3),'len':n['len'],'offset':n['offset'],'sha16':n['sha16']})+'\n')
    p1={'event':'phase1_64B','ok':bool(good_stream and seq>0 and notifs and nbytes==len(expected)),'samples_sent':seq,'sent_bytes':len(expected),'got_bytes':len(got_stream),
        'sent_sha256':sha256(expected),'got_sha256':sha256(got_stream),'first_diff':fd,
        'start_t':round(p1_start-T0,3),'end_t':round(p1_end-T0,3),'duration_s':round(p1_end-p1_start,3),
        'notif_count':len(notifs),'notif_total':nbytes,'notif_len_hist':dict(collections.Counter(str(x['len']) for x in notifs)),
        'gatt_cmd_count_during_phase1':0,'sample_meta_tail':sample_meta[-3:],
        'stream_extra':len(got_stream)-len(expected)}
    EV.add(**p1); print('PHASE1',p1['ok'],'samples',seq,'sent',len(expected),'got',len(got_stream),'firstdiff',fd,'notifs',len(notifs),'dur',p1['duration_s'])
    if not p1['ok']:
        open('/tmp/dp06b-r5/evidence/r5_phase1_run2_fail_got.bin','wb').write(got_stream)
        open('/tmp/dp06b-r5/evidence/r5_phase1_run2_fail_sent.bin','wb').write(expected)
    # Phase 2: 660-1800s; identity every 60s, 4096 samples every 120s; concurrent mgmt at sample times
    p2_start=time.monotonic(); mgmt_recs=[]; sample_recs=[]; next_minute=T0+660.0
    sample_minutes=set(int(m) for m in range(720,1800,120))
    while next_minute < T0+1800.0:
        now=time.monotonic()
        if next_minute>now: await asyncio.sleep(next_minute-now)
        if not c.cli.is_connected:
            EV.add(event='unexpected_disconnect',phase='phase2',t=round(time.monotonic()-T0,3)); print('DISCONNECT phase2'); break
        m=int(round(next_minute-T0))
        if m in sample_minutes:
            sr=await send_4096(c,uart,f'min{m}',concurrent_cmd=True)
            sample_recs.append(sr)
        else:
            mg=await ident(c,f'min{m}')
            mgmt_recs.append(mg)
            if not mg['ok']:
                print('MGMT FAIL',m); break
        # subsequent minutes: if sample minute, identity was issued inside send; still need mgmt record list? add cmd record via send returns cmd; okay
        next_minute+=60.0
    p2_end=time.monotonic()
    EV.add(event='phase2_summary',start_t=round(p2_start-T0,3),end_t=round(p2_end-T0,3),duration_s=round(p2_end-p2_start,3),
           mgmt_only=[r['ok'] for r in mgmt_recs],mgmt_only_max_latency_ms=max([r['latency_ms'] for r in mgmt_recs],default=0),
           samples=[{'label':r['label'],'ok':r['ok'],'got_len':r['got_len'],'first_diff':r['first_diff'],'cmd_ok':r['cmd_ok'],'cmd_latency_ms':r['cmd_latency_ms'],'notif_count':r['notif_count']} for r in sample_recs])
    # wait until t>=1800
    while time.monotonic()<T0+1800.0:
        if not c.cli.is_connected:
            EV.add(event='unexpected_disconnect',phase='wait1800',t=round(time.monotonic()-T0,3)); print('DISCONNECT wait1800'); break
        await asyncio.sleep(0.5)
    # final on same connection at >=1800
    rfinal_ident=await ident(c,'final_identity_1800')
    rfinal_sample=await send_4096(c,uart,'final_1800')
    await asyncio.sleep(1.0)
    tail_final=c.take_data()
    t_plan=time.monotonic()
    EV.add(event='planned_disconnect',t_zero_elapsed=round(t_plan-T0,3),uptime_conn=round(t_plan-t_conn,3),final_ident_ok=rfinal_ident['ok'],final_sample_ok=rfinal_sample['ok'],final_tail_bytes=len(tail_final),connected_before_disconnect=c.cli.is_connected)
    print('PLANNED_DISCONNECT elapsed',round(t_plan-T0,3),'ident',rfinal_ident['ok'],'sample',rfinal_sample['ok'],'tail',len(tail_final))
    try: await c.close()
    except Exception as e: print('close err',e)
    await asyncio.sleep(1.0)
    uart.close()
    # Post-test verification on a new connection (explicitly separate; not part of long session)
    EV.add(event='post_session_start',t_since_zero=round(time.monotonic()-T0,3))
    try:
        c2=await open_session(); c2.clear_data()
        pi=await c2.v1('device.info',{},timeout=10,token=False)
        pst=await c2.v1('device.status',{},timeout=10)
        pcfg=await c2.v1('config.get',{'domains':['mqtt','uart','datapipe','network','bluetooth']},timeout=20)
        prt=await get_uart_runtime(c2)
        EV.add(event='post_session_verify',t_since_zero=round(time.monotonic()-T0,3),info=mask(pi),status={'uptime_ms':(pst.get('data') or {}).get('uptime_ms'),'reset_reason':(pst.get('data') or {}).get('reset_reason'),'partition':(pst.get('data') or {}).get('partition'),'mqtt':(pst.get('data') or {}).get('mqtt'),'network':{k:(pst.get('data',{}).get('network') or {}).get(k) for k in ('sta_connected','sta_has_ip','cfg_state','mqtt_connected')},'ble':(pst.get('data') or {}).get('ble')},config=mask(pcfg),uart_runtime={k:prt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')})
        print('POST_VERIFY info', (pi.get('data') or {}).get('build_sha'), 'uptime', (pst.get('data') or {}).get('uptime_ms'), 'mqtt', ((pst.get('data') or {}).get('mqtt') or {}).get('connected'))
        await c2.close()
    except Exception as e:
        EV.add(event='post_session_error',error=f'{type(e).__name__}: {e}')
        print('POST ERROR',e)
    EV.add(event='summary',expect_sha=EXPECT,initial_ok=r0['ok'],t60_ok=r60['ok'],first4096_ok=first2['ok'],phase1_ok=p1['ok'],final_ident_ok=rfinal_ident['ok'],final_sample_ok=rfinal_sample['ok'],long_duration_s=round(t_plan-T0,3))
asyncio.run(main())
