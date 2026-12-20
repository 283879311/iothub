import asyncio, sys, json, time
sys.path.insert(0, '/tmp/dp07a-20261220')
from dp07a_lib import *
EV=Evidence('/tmp/dp07a-20261220/evidence/E3_cr02.jsonl', reset=True)

def sub_info(b,p):
    if not b: return None
    idx=p.find(b)
    return {'len':len(b),'sha256':sha256(b),'is_prefix':p.startswith(b),'found_at':idx if idx>=0 else None}

async def set_route_rpc(pc,u,b,m,label):
    await asyncio.sleep(0.3)
    req={'id':f'd07a-cr02-{label}-{int(time.time()*1000)}','version':'1.0','cmd':'config.set','args':{'patch':{'data_route_uart1':u,'data_route_ble':b,'data_route_mqtt':m}}}
    resp,cnt,lat=await mqtt_rpc(pc,req,5)
    ok=bool(resp and resp.get('ok'))
    EV.add(event='route_rpc',label=label,want=[u,b,m],response=mask(resp),latency_s=lat,response_count=cnt,ok=ok)
    if not ok: raise RuntimeError(f'route rpc {label} failed: {mask(resp)}')
    return resp,lat

async def cr02_idle(c,uart,pc,trials=3):
    out=[]; allok=True
    for tr in range(trials):
        await set_routes_ble(c,2,0,0,f'CR02_IDLE_{tr}_before_ble',EV)
        await asyncio.sleep(0.5)
        resp1,lat1=await set_route_rpc(pc,4,0,0,f'idle{tr}_to_mqtt')
        await asyncio.sleep(0.5)
        p=make_payload(128,f'D07A|CR02IDLE|MQTT|T{tr}|',seed=f'd07acr02idlem-{tr}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02); mark=pc.mark()
        t0=time.time(); await asyncio.to_thread(uart.write,p)
        got,msgs=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,128,4.0,mark,0.1)
        dt=round((time.time()-t0)*1000,1)
        await asyncio.sleep(0.15); extra_b=c.take_data(); extra_u=await asyncio.to_thread(uart.read_for,0.05)
        m_ok=(got==p and len(extra_b)==0 and len(extra_u)==0)
        resp2,lat2=await set_route_rpc(pc,2,0,0,f'idle{tr}_to_ble')
        await asyncio.sleep(0.5)
        p2=make_payload(128,f'D07A|CR02IDLE|BLE|T{tr}|',seed=f'd07acr02idleb-{tr}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02); mark2=pc.mark()
        t1=time.time(); await asyncio.to_thread(uart.write,p2)
        got_b=await wait_ble(c,128,4.0,0.1)
        dt_b=round((time.time()-t1)*1000,1)
        await asyncio.sleep(0.15); extra_b2=c.take_data(); extra_u2=await asyncio.to_thread(uart.read_for,0.05)
        up2=b''.join(m['payload'] for m in pc.since(mark2) if m['topic']==UP_TOPIC)
        b_ok=(got_b==p2 and len(extra_b2)==0 and len(extra_u2)==0 and len(up2)==0)
        ok=bool(m_ok and b_ok)
        rec={'scenario':'CR02_IDLE_FIRST_128','trial':tr,'ok':ok,'to_mqtt_ok':m_ok,'to_mqtt_first_ms':dt,'to_mqtt_len':len(got),'to_mqtt_extra_ble':len(extra_b),'to_mqtt_extra_uart':len(extra_u),
             'to_mqtt_route_rpc_s':lat1,'to_ble_ok':b_ok,'to_ble_first_ms':dt_b,'to_ble_len':len(got_b),'to_ble_extra_ble':len(extra_b2),'to_ble_extra_uart':len(extra_u2),'to_ble_extra_up':len(up2),'to_ble_route_rpc_s':lat2}
        EV.add(event='cr02_idle',**rec); out.append(rec); allok &= ok
        print('CR02_IDLE',tr,'ok',ok,'mqtt_first_ms',dt,'ble_first_ms',dt_b,flush=True)
    return {'trial_results':[r['ok'] for r in out],'ok':bool(allok and len(out)==trials),'trials':out}

async def cr02_switch_burst(c,uart,pc,trials=3):
    out=[]; allok=True
    for tr in range(trials):
        await set_routes_ble(c,2,0,0,f'CR02_BURST_{tr}_before',EV)
        await asyncio.sleep(0.1)
        p=make_payload(4096,f'D07A|CR02BURST|T{tr}|',seed=f'd07acr02burst-{tr}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02); mark=pc.mark()
        t0=time.time()
        wtask=asyncio.create_task(asyncio.to_thread(uart.write,p))
        await asyncio.sleep(0.02)
        tsw=time.time()
        r=await fast_config_set(c,{'data_route_uart1':4,'data_route_ble':0,'data_route_mqtt':0})
        sw_ms=round((time.time()-tsw)*1000,1)
        await wtask
        await asyncio.sleep(0.8)
        ble_old=c.take_data()
        await asyncio.sleep(0.3)
        ble_old_late=c.take_data(); ble_old=ble_old+ble_old_late
        # collect MQTT bytes during switch window
        await asyncio.sleep(0.2)
        up_old_msgs=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        up_old=b''.join(m['payload'] for m in up_old_msgs)
        # new marker after cutover, expect only MQTT
        await asyncio.sleep(0.2); mark2=pc.mark(); c.clear_data(); await asyncio.to_thread(uart.flush_input)
        p2=make_payload(128,f'D07A|CR02BURSTNEW|T{tr}|',seed=f'd07acr02burstnew-{tr}')
        t1=time.time(); await asyncio.to_thread(uart.write,p2)
        got,msgs=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,128,4.0,mark2,0.1)
        dt2=round((time.time()-t1)*1000,1)
        await asyncio.sleep(0.15); extra_b=c.take_data(); extra_u=await asyncio.to_thread(uart.read_for,0.05)
        m_new_ok=(got==p2 and len(extra_b)==0 and len(extra_u)==0)
        ble_prefix_ok=(len(ble_old)<=len(p) and p.startswith(ble_old))
        # MQTT old bytes may be suffix/FIFO boundary; record but require contiguous substring of old payload
        up_old_sub=(up_old==b'' or (up_old in p))
        ok=bool(ble_prefix_ok and up_old_sub and m_new_ok and r.get('ok'))
        rec={'scenario':'CR02_SWITCH_DURING_BURST','trial':tr,'ok':ok,'switch_ms':sw_ms,'switch_response_ok':r.get('ok'),
             'ble_old_len':len(ble_old),'ble_old_is_prefix':ble_prefix_ok,'ble_old':sub_info(ble_old,p),
             'mqtt_old_len':len(up_old),'mqtt_old_substring':up_old_sub,'mqtt_old':sub_info(up_old,p),'mqtt_old_msgs':len(up_old_msgs),
             'new_mqtt_ok':m_new_ok,'new_mqtt_ms':dt2,'new_len':len(got),'extra_ble':len(extra_b),'extra_uart':len(extra_u),
             'boundary_note':'Bytes in HW FIFO/line at cutover may be classified into new generation; Host tests cover exact in-flight/backlog boundary.'}
        EV.add(event='cr02_burst',**rec); out.append(rec); allok &= ok
        print('CR02_BURST',tr,'ok',ok,'sw_ms',sw_ms,'ble_old',len(ble_old),'mqtt_old',len(up_old),'new_ok',m_new_ok,flush=True)
        await asyncio.sleep(0.2)
    return {'trial_results':[r['ok'] for r in out],'ok':bool(allok and len(out)==trials),'trials':out}

async def cr02_quick_switch(c,uart,pc,trials=3):
    out=[]; allok=True
    for tr in range(trials):
        await set_routes_ble(c,2,0,0,f'CR02_QUICK_{tr}_before',EV)
        await asyncio.sleep(0.1)
        p=make_payload(600,f'D07A|CR02QUICK|T{tr}|',seed=f'd07acr02quick-{tr}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
        wtask=asyncio.create_task(asyncio.to_thread(uart.write,p))
        await asyncio.sleep(0.005)
        t1=time.time(); r1=await fast_config_set(c,{'data_route_uart1':4,'data_route_ble':0,'data_route_mqtt':0}); lat1=round((time.time()-t1)*1000,1)
        t2=time.time(); r2=await fast_config_set(c,{'data_route_uart1':2,'data_route_ble':0,'data_route_mqtt':0}); lat2=round((time.time()-t2)*1000,1)
        await wtask
        await asyncio.sleep(0.5); old_all=c.take_data()
        await asyncio.sleep(0.3); old_late=c.take_data()
        # new 128 after quick switch back
        c.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
        p2=make_payload(128,f'D07A|CR02QUICKNEW|T{tr}|',seed=f'd07acr02quicknew-{tr}')
        await asyncio.to_thread(uart.write,p2)
        got=await wait_ble(c,128,3.5,0.2); tail=c.take_data()
        old_ok=(len(old_all)<=len(p) and p.startswith(old_all) and len(old_late)==0)
        new_ok=(got==p2 and len(tail)==0)
        ok=bool(r1.get('ok') and r2.get('ok') and old_ok and new_ok)
        rec={'scenario':'CR02_QUICK_SWITCH_BACK','trial':tr,'ok':ok,'switch_to_mqtt_ms':lat1,'switch_back_ble_ms':lat2,
             'old_ble_total':len(old_all),'old_ble_is_prefix':p.startswith(old_all) if len(old_all)<=len(p) else False,
             'old_ble_info':sub_info(old_all,p),'old_ble_late':len(old_late),'old_ble_late_info':sub_info(old_late,p),
             'new_ble_len':len(got),'new_ble_ok':got==p2,'new_ble_tail':len(tail)}
        EV.add(event='cr02_quick',**rec); out.append(rec); allok &= ok
        print('CR02_QUICK',tr,'ok',ok,'old',len(old_all),'late',len(old_late),'new',len(got),got==p2,flush=True)
        await asyncio.sleep(0.2)
    return {'trial_results':[r['ok'] for r in out],'ok':bool(allok and len(out)==trials),'trials':out}

async def cr02_other_source(c,uart,pc,trials=3):
    out=[]; allok=True
    for tr in range(trials):
        await set_routes_ble(c,2,0,0,f'CR02_OTHER_{tr}_before',EV)
        await asyncio.sleep(0.1)
        p=make_payload(728,f'D07A|CR02OTHER|T{tr}|',seed=f'd07acr02other-{tr}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02); mark=pc.mark()
        wtask=asyncio.create_task(asyncio.to_thread(uart.write,p))
        await asyncio.sleep(0.005)
        tsw=time.time(); r=await fast_config_set(c,{'data_route_uart1':2,'data_route_ble':0,'data_route_mqtt':1}); sw_ms=round((time.time()-tsw)*1000,1)
        await wtask
        await asyncio.sleep(0.5); got=c.take_data(); await asyncio.sleep(0.2); tail=c.take_data(); got+=tail
        up=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
        full_ok=(got==p and len(up)==0)
        # new 128 still goes to BLE because UART1 route unchanged
        await asyncio.sleep(0.1); c.clear_data(); await asyncio.to_thread(uart.flush_input)
        p2=make_payload(128,f'D07A|CR02OTHERNEW|T{tr}|',seed=f'd07acr02othernew-{tr}')
        await asyncio.to_thread(uart.write,p2)
        got2=await wait_ble(c,128,3.0,0.15); tail2=c.take_data()
        new_ok=(got2==p2 and len(tail2)==0)
        ok=bool(r.get('ok') and full_ok and new_ok)
        rec={'scenario':'CR02_OTHER_SOURCE_CHANGE','trial':tr,'ok':ok,'switch_ms':sw_ms,'full_728_len':len(got),'full_728_exact':got==p,'full_728_sha256':sha256(got),
             'sent_sha256':sha256(p),'extra_up':len(up),'new_ble_len':len(got2),'new_ble_ok':got2==p2,'new_ble_tail':len(tail2)}
        EV.add(event='cr02_other',**rec); out.append(rec); allok &= ok
        print('CR02_OTHER',tr,'ok',ok,'len',len(got),got==p,'new',got2==p2,flush=True)
        await asyncio.sleep(0.2)
        await set_routes_ble(c,2,0,0,f'CR02_OTHER_{tr}_restore',EV)
    return {'trial_results':[r['ok'] for r in out],'ok':bool(allok and len(out)==trials),'trials':out}

async def cr02_throughput(c,uart,pc):
    await set_routes_ble(c,4,0,0,'CR02_THROUGHPUT_route',EV)
    await asyncio.sleep(0.3)
    before=latest_pipe_snapshots(); EV.add(event='throughput_pipe_before',snapshots=before)
    msgs=[make_payload(4096,f'D07A|CR02TP|{i:02d}|',seed=f'd07acr02tp-{i}') for i in range(10)]
    full=b''.join(msgs)
    await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.05); mark=pc.mark()
    t0=time.time()
    for m in msgs:
        await asyncio.to_thread(uart.write,m)
    tw=round(time.time()-t0,3)
    got,rawmsgs=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,len(full),20.0,mark,0.3)
    tr=round(time.time()-t0,3)
    await asyncio.sleep(0.2)
    more=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
    total=sum(len(m['payload']) for m in more)
    after_extra=total-len(got)
    ok=(got==full and len(got)==len(full) and after_extra==0)
    ref=min([v['dev_ms'] for v in before.values()],default=0) if all(p in before for p in (0,1,2)) else 0
    after=await wait_fresh_pipe(ref,timeout=40)
    delta=pipe_delta(before,after) if after else None
    # Save throughput bytes? not in evidence; only hashes/lengths
    rec={'scenario':'CR02_UART_THROUGHPUT_QUEUE','ok':ok,'messages':10,'sent_bytes':len(full),'got_bytes':len(got),'sent_sha256':sha256(full),'got_sha256':sha256(got),
         'first_diff':first_diff(full,got),'write_elapsed_s':tw,'recv_elapsed_s':tr,'throughput_Bps':round(len(got)/tr,1) if tr else None,
         'up_msg_count':len(more),'up_msg_lens':[len(m['payload']) for m in more][:20],'extra_up_bytes':after_extra,
         'pipe_before':before,'pipe_after':after,'pipe_delta':delta,'diag_snapshot_available':after is not None}
    EV.add(event='cr02_throughput',**rec)
    print('CR02_TP',ok,'bytes',len(got),'/',len(full),'write_s',tw,'recv_s',tr,'Bps',rec['throughput_Bps'],'delta',delta,flush=True)
    return {'ok':ok,'trials':rec}

async def main():
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='d07acr02')
    pc.connect(8); sub_rpc=pc.subscribe(CUSTOM_RESP,1,5); sub_up=pc.subscribe(UP_TOPIC,1,5)
    EV.add(event='custom_preflight',sub_rpc=sub_rpc,sub_up=sub_up)
    c=await open_session(); await check_identity(c,EV); sw=await ensure_custom(c); EV.add(event='custom_backend',**sw)
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    res={}
    res['CR02_IDLE_FIRST_128']=await cr02_idle(c,uart,pc,3)
    res['CR02_SWITCH_DURING_BURST']=await cr02_switch_burst(c,uart,pc,3)
    res['CR02_QUICK_SWITCH_BACK']=await cr02_quick_switch(c,uart,pc,3)
    res['CR02_OTHER_SOURCE_CHANGE']=await cr02_other_source(c,uart,pc,3)
    res['CR02_UART_THROUGHPUT_QUEUE']=await cr02_throughput(c,uart,pc)
    await set_routes_ble(c,2,5,2,'CR02_restore_routes',EV)
    allok=all(v.get('ok') for v in res.values())
    EV.add(event='summary',phase='E3_CR02',results={k:v.get('ok') for k,v in res.items()},overall_ok=allok)
    print('SUMMARY',json.dumps({'overall_ok':allok,'results':{k:v.get('ok') for k,v in res.items()}},ensure_ascii=False),flush=True)
    uart.close(); pc.close(); await c.close()
asyncio.run(main())
