import asyncio, sys, json, time
sys.path.insert(0, '/tmp/dp07a-20261220')
from dp07a_lib import *
EV=Evidence('/tmp/dp07a-20261220/evidence/E3b_cr02.jsonl', reset=True)

def sub_info(b,p):
    if not b: return None
    idx=p.find(b)
    return {'len':len(b),'sha256':sha256(b),'is_prefix':p.startswith(b),'found_at':idx if idx>=0 else None}
def notif_info(c,lm,t0):
    xs=c.data_log_since(lm); return len(xs), sum(x['len'] for x in xs)

async def cr02_burst(c,uart,pc,trials=3):
    out=[]; allok=True
    for tr in range(trials):
        await set_routes_ble(c,2,0,0,f'CR02B_BURST_{tr}_before',EV)
        await asyncio.sleep(0.1)
        p=make_payload(4096,f'D07A|CR02BURST|T{tr}|',seed=f'd07acr02bburst-{tr}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02); mark=pc.mark()
        wtask=asyncio.create_task(asyncio.to_thread(uart.write,p))
        await asyncio.sleep(0.02)
        tsw=time.time(); r=await fast_config_set(c,{'data_route_uart1':4,'data_route_ble':0,'data_route_mqtt':0}); sw_ms=round((time.time()-tsw)*1000,1)
        await wtask
        # wait for MQTT uplink quiescence (old data from wire/FIFO tail may drain)
        last_len=-1; stable_since=time.time(); drain_start=time.time(); up_old=b''; msgs=[]
        while time.time()-drain_start<8.0:
            msgs=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
            cur=sum(len(m['payload']) for m in msgs)
            if cur!=last_len:
                last_len=cur; stable_since=time.time()
            elif time.time()-stable_since>=0.9:
                break
            await asyncio.sleep(0.05)
        up_old=b''.join(m['payload'] for m in msgs)
        ble_old=c.take_data(); await asyncio.sleep(0.2); ble_old+=c.take_data()
        drain_s=round(time.time()-drain_start,2)
        # now send new 128 marker, expect exact single 128
        c.clear_data(); await asyncio.to_thread(uart.flush_input); mark2=pc.mark(); await asyncio.sleep(0.02)
        p2=make_payload(128,f'D07A|CR02BURSTNEW|T{tr}|',seed=f'd07acr02bburstnew-{tr}')
        t1=time.time(); await asyncio.to_thread(uart.write,p2)
        got,bmsgs=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,128,4.0,mark2,0.15)
        dt2=round((time.time()-t1)*1000,1)
        await asyncio.sleep(0.2)
        allm=[m for m in pc.since(mark2) if m['topic']==UP_TOPIC]
        allb=b''.join(m['payload'] for m in allm)
        extra_b=c.take_data(); extra_u=await asyncio.to_thread(uart.read_for,0.05)
        m_new_ok=(allb==p2 and len(extra_b)==0 and len(extra_u)==0)
        ble_prefix_ok=(len(ble_old)<=len(p) and p.startswith(ble_old))
        up_old_sub=(up_old==b'' or (up_old in p))
        ok=bool(ble_prefix_ok and up_old_sub and m_new_ok and r.get('ok'))
        rec={'scenario':'CR02_SWITCH_DURING_BURST','trial':tr,'ok':ok,'switch_ms':sw_ms,'switch_response_ok':r.get('ok'),'drain_wait_s':drain_s,
             'ble_old_len':len(ble_old),'ble_old_is_prefix':ble_prefix_ok,'ble_old':sub_info(ble_old,p),
             'mqtt_old_len':len(up_old),'mqtt_old_substring':up_old_sub,'mqtt_old':sub_info(up_old,p),'mqtt_old_msgs':len(msgs),'mqtt_old_msg_lens':[len(m['payload']) for m in msgs][:30],
             'new_mqtt_ok':m_new_ok,'new_mqtt_ms':dt2,'new_len':len(allb),'new_msg_count':len(allm),'new_msg_lens':[len(m['payload']) for m in allm],
             'extra_ble':len(extra_b),'extra_uart':len(extra_u)}
        EV.add(event='cr02_burst',**rec); out.append(rec); allok &= ok
        print('CR02B_BURST',tr,'ok',ok,'sw_ms',sw_ms,'drain',drain_s,'ble_old',len(ble_old),'mqtt_old',len(up_old),'new',len(allb),m_new_ok,flush=True)
        await asyncio.sleep(0.2)
    return {'trial_results':[r['ok'] for r in out],'ok':bool(allok and len(out)==trials),'trials':out}

async def cr02_quick(c,uart,pc,trials=3):
    out=[]; allok=True
    for tr in range(trials):
        await set_routes_ble(c,2,0,0,f'CR02B_QUICK_{tr}_before',EV)
        await asyncio.sleep(0.1)
        p=make_payload(600,f'D07A|CR02QUICK|T{tr}|',seed=f'd07acr02bquick-{tr}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
        wtask=asyncio.create_task(asyncio.to_thread(uart.write,p))
        await asyncio.sleep(0.005)
        t1=time.time(); r1=await fast_config_set(c,{'data_route_uart1':4,'data_route_ble':0,'data_route_mqtt':0}); lat1=round((time.time()-t1)*1000,1)
        # Respect device 200 ms BLE command window before second command
        spent=time.time()-t1
        if spent<0.24: await asyncio.sleep(0.24-spent)
        t2=time.time(); r2=await fast_config_set(c,{'data_route_uart1':2,'data_route_ble':0,'data_route_mqtt':0}); lat2=round((time.time()-t2)*1000,1)
        await wtask
        await asyncio.sleep(0.5); old_all=c.take_data()
        await asyncio.sleep(0.3); old_late=c.take_data()
        c.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
        p2=make_payload(128,f'D07A|CR02QUICKNEW|T{tr}|',seed=f'd07acr02bquicknew-{tr}')
        await asyncio.to_thread(uart.write,p2)
        got=await wait_ble(c,128,3.5,0.2); tail=c.take_data()
        l2=c.take_data()
        old_ok=(len(old_all)<=len(p) and p.startswith(old_all) and len(old_late)==0)
        new_ok=(got==p2 and len(tail)==0)
        ok=bool(r1.get('ok') and r2.get('ok') and old_ok and new_ok)
        rec={'scenario':'CR02_QUICK_SWITCH_BACK','trial':tr,'ok':ok,'switch_to_mqtt_ms':lat1,'switch_back_ble_ms':lat2,
             'rate_spacing_s':round((t2-t1),3),'r1_ok':r1.get('ok'),'r2_ok':r2.get('ok'),
             'old_ble_total':len(old_all),'old_ble_is_prefix':p.startswith(old_all) if len(old_all)<=len(p) else False,
             'old_ble_info':sub_info(old_all,p),'old_ble_late':len(old_late),'old_ble_late_info':sub_info(old_late,p),
             'new_ble_len':len(got),'new_ble_ok':got==p2,'new_ble_tail':len(tail)}
        EV.add(event='cr02_quick',**rec); out.append(rec); allok &= ok
        print('CR02B_QUICK',tr,'ok',ok,'r1',r1.get('ok'),'r2',r2.get('ok'),'old',len(old_all),'late',len(old_late),'new',len(got),got==p2,flush=True)
        await asyncio.sleep(0.2)
    return {'trial_results':[r['ok'] for r in out],'ok':bool(allok and len(out)==trials),'trials':out}

async def paced_u2b(c,uart,pc,rounds=10):
    await set_routes_ble(c,2,0,0,'CR02B_PACED_U2B_route',EV)
    await asyncio.sleep(0.3); res=[]; allok=True
    for r in range(rounds):
        p=make_payload(4096,f'D07A|U2B4096|R{r:02d}|',seed=f'd07au2b-{r}')
        c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02); mark=pc.mark()
        t0=time.time(); await asyncio.to_thread(uart.write,p)
        got=await wait_ble(c,4096,8.0,0.25); dt=round(time.time()-t0,3)
        await asyncio.sleep(0.15); extra=c.take_data(); extra_u=await asyncio.to_thread(uart.read_for,0.05)
        up=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
        ncnt,ntot=notif_info(c,lm,t0)
        ok=bool(got==p and len(extra)==0 and len(extra_u)==0 and len(up)==0)
        rec={'dir':'UART1_to_BLE','round':r,'ok':ok,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),
             'first_diff':first_diff(p,got),'elapsed_s':dt,'notif_count':ncnt,'notif_total':ntot,'extra_ble':len(extra),'extra_uart':len(extra_u),'extra_up':len(up)}
        EV.add(event='paced_4096',**rec); res.append(rec); allok &= ok
        print('U2B4096',r,'ok',ok,'len',len(got),'s',dt,'notifs',ncnt,flush=True)
        await asyncio.sleep(0.1)
    return {'trial_results':[r['ok'] for r in res],'ok':bool(allok and len(res)==rounds),'rounds':len(res)}

async def paced_u2m(c,uart,pc,rounds=10):
    await set_routes_ble(c,4,0,0,'CR02B_PACED_U2M_route',EV)
    await asyncio.sleep(0.3); res=[]; allok=True
    for r in range(rounds):
        p=make_payload(4096,f'D07A|U2M4096|R{r:02d}|',seed=f'd07au2m-{r}')
        await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02); mark=pc.mark()
        t0=time.time(); await asyncio.to_thread(uart.write,p)
        got,msgs=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,4096,10.0,mark,0.25)
        await asyncio.sleep(0.25)
        allm=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        allb=b''.join(m['payload'] for m in allm); dt=round(time.time()-t0,3)
        extra_u=await asyncio.to_thread(uart.read_for,0.05); extra_b=c.take_data()
        ok=bool(allb==p and len(extra_u)==0 and len(extra_b)==0)
        rec={'dir':'UART1_to_MQTT','round':r,'ok':ok,'sent_len':len(p),'got_len':len(allb),'sent_sha256':sha256(p),'got_sha256':sha256(allb),
             'first_diff':first_diff(p,allb),'elapsed_s':dt,'up_msg_count':len(allm),'up_msg_lens':[len(m['payload']) for m in allm][:25],
             'extra_up_bytes':len(allb)-len(p),'extra_uart':len(extra_u),'extra_ble':len(extra_b)}
        EV.add(event='paced_4096',**rec); res.append(rec); allok &= ok
        print('U2M4096',r,'ok',ok,'len',len(allb),'msgs',len(allm),'s',dt,flush=True)
        await asyncio.sleep(0.1)
    return {'trial_results':[r['ok'] for r in res],'ok':bool(allok and len(res)==rounds),'rounds':len(res)}

async def main():
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='d07ae3b')
    pc.connect(8); sub_rpc=pc.subscribe(CUSTOM_RESP,1,5); sub_up=pc.subscribe(UP_TOPIC,1,5)
    c=await open_session(); await check_identity(c,EV); sw=await ensure_custom(c); EV.add(event='custom_backend',**sw)
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    res={}
    res['CR02_SWITCH_DURING_BURST']=await cr02_burst(c,uart,pc,3)
    res['CR02_QUICK_SWITCH_BACK']=await cr02_quick(c,uart,pc,3)
    # Fresh baseline snapshot before paced throughput window
    latest=latest_pipe_snapshots(); ref=max([v['dev_ms'] for v in latest.values()],default=0)
    pre=await wait_fresh_pipe(ref,timeout=35)
    EV.add(event='throughput_pipe_pre',snapshots=pre)
    res['UART1_TO_BLE_4096_PACED']=await paced_u2b(c,uart,pc,10)
    res['UART1_TO_MQTT_4096_PACED']=await paced_u2m(c,uart,pc,10)
    if pre:
        ref2=max([v['dev_ms'] for v in pre.values()],default=0)
        post=await wait_fresh_pipe(ref2,timeout=35)
    else: post=None
    delta=pipe_delta(pre,post) if pre and post else None
    EV.add(event='throughput_pipe_post',pre=pre,post=post,delta=delta,diag_snapshot_available=post is not None)
    res['throughput_window']={'ok':bool(post is not None and delta is not None and delta.get('0',{}).get('overrun',0)==0 and delta.get('0',{}).get('drop',0)==0),
                              'pre':pre,'post':post,'delta':delta,'note':'Paced 10x4096 UART1->BLE then 10x4096 UART1->MQTT; delta includes both windows.'}
    await set_routes_ble(c,2,5,2,'CR02B_restore_routes',EV)
    overall=all(v.get('ok') for v in (res['CR02_SWITCH_DURING_BURST'],res['CR02_QUICK_SWITCH_BACK'],res['UART1_TO_BLE_4096_PACED'],res['UART1_TO_MQTT_4096_PACED']))
    EV.add(event='summary',phase='E3b_CR02',overall_ok=overall,results={k:(v.get('ok') if isinstance(v,dict) else None) for k,v in res.items()})
    print('SUMMARY',json.dumps({'overall_ok':overall,'results':{k:(v.get('ok') if isinstance(v,dict) else None) for k,v in res.items()},'pipe_delta':delta},ensure_ascii=False),flush=True)
    uart.close(); pc.close(); await c.close()
asyncio.run(main())
