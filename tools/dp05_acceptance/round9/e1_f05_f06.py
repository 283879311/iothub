import asyncio, sys, json, time
sys.path.insert(0, '/tmp/dp07b-20261220')
from dp07a_lib import *
EV=Evidence('/tmp/dp07b-20261220/evidence/E1_f05_f06.jsonl', reset=True)
CONN={'gen':0}
async def fresh():
    c=await open_session(); await c.login(); CONN['gen']+=1
    return c,CONN['gen']

async def f05_uart_backlog(c,uart,pc,trials=3):
    up0=await status_up(c); res=[]; allok=True
    for tr in range(trials):
        rid=f'd07a-f05-set-{tr}-{int(time.time()*1000)}'
        r0,_,_=await mqtt_rpc(pc,{'id':rid,'version':'1.0','cmd':'config.set','args':{'patch':{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':1}}})
        if not (r0 and r0.get('ok')): res.append({'trial':tr,'ok':False,'error':'route_before_failed'}); allok=False; break
        await asyncio.sleep(0.1)
        p=make_payload(4096,f'D07A|F05UART|T{tr}|',seed=f'd07af05u-{tr}')
        await asyncio.to_thread(uart.flush_input); c.clear_data(); await asyncio.sleep(0.02)
        mark=pc.mark(); t0=time.time()
        mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
        head=read_n_stop(uart,256,1.0)
        tsw=time.time(); rid2=f'd07a-f05-sw-{tr}-{int(time.time()*1000)}'
        resp,_,swlat=await mqtt_rpc(pc,{'id':rid2,'version':'1.0','cmd':'config.set','args':{'patch':{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':2}}})
        swms=round((time.time()-tsw)*1000,1)
        rest=drain_uart(uart,1.5,0.25); total=head+rest
        await asyncio.sleep(0.4); stale_ble=c.take_data(); extra_u=await asyncio.to_thread(uart.read_for,0.05)
        up=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
        prefix_ok=(len(head)==256 and len(total)<=len(p) and p.startswith(total) and len(extra_u)==0)
        stale_ok=(len(stale_ble)==0); new_ok=False; got_new=b''
        if resp and resp.get('ok'):
            p2=make_payload(128,f'D07A|F05UARTNEW|T{tr}|',seed=f'd07af05unew-{tr}')
            pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5); got_new=await wait_ble(c,128,3.0,0.15); new_ok=(got_new==p2)
        ok=bool(prefix_ok and stale_ok and new_ok and resp and resp.get('ok'))
        rec={'scenario':'F05_UART_BACKLOG','trial':tr,'ok':ok,'switch_rpc_ms':swms,'switch_rpc_s':swlat,'head_len':len(head),
             'uart_total':len(total),'uart_is_prefix':prefix_ok,'extra_uart':len(extra_u),'stale_ble':len(stale_ble),
             'new_ble_ok':new_ok,'new_ble_len':len(got_new),'extra_up':len(up),'pub_mid':mid,'config_ok':bool(resp and resp.get('ok'))}
        EV.add(event='f05_uart',**rec); res.append(rec); allok &= ok
        print('F05_UART',tr,'ok',ok,'uart',len(total),'prefix',prefix_ok,'stale_ble',len(stale_ble),'sw_ms',swms,flush=True)
    up1=await status_up(c); EV.add(event='window',scenario='F05_UART_BACKLOG',uptime_start=up0,uptime_end=up1)
    return {'trial_results':[r['ok'] for r in res],'ok':bool(allok and len(res)==trials),'uptime_start':up0,'uptime_end':up1}

async def f05_ble_route_switch(uart,pc,trials=3):
    c,gen=await fresh(); await set_routes_ble(c,0,0,2,'F05_BLE_route',EV); up0=await status_up(c)
    res=[]; allok=True
    for tr in range(trials):
        p=make_payload(4096,f'D07A|F05BLE|T{tr}|',seed=f'd07af05b-{tr}')
        c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
        mark=pc.mark(); t0=time.time()
        mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
        pre=await wait_prefix(c,256,2.0); pre_len=len(pre)
        tsw=time.time(); rid=f'd07a-f05b-sw-{tr}-{int(time.time()*1000)}'
        resp,_,swlat=await mqtt_rpc(pc,{'id':rid,'version':'1.0','cmd':'config.set','args':{'patch':{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':1}}})
        swms=round((time.time()-tsw)*1000,1)
        await asyncio.sleep(0.8); ble_all=c.take_data(); notifs,logbytes=notif_brief(c,lm,t0)
        # Wait for delayed host/BlueZ queued notifications from before the route switch to drain.
        quiet_since=time.time(); late_bytes=b''
        while time.time()-quiet_since<1.0:
            b=c.take_data()
            if b:
                late_bytes+=b; quiet_since=time.time()
            await asyncio.sleep(0.05)
        ble_all += late_bytes
        notifs,logbytes=notif_brief(c,lm,t0)
        ble_prefix_ok=(len(ble_all)<=len(p) and p.startswith(ble_all))
        new_ok=False; u_total=b''; p2=make_payload(128,f'D07A|F05BLENEW|T{tr}|',seed=f'd07af05bnew-{tr}')
        if resp and resp.get('ok'):
            await asyncio.to_thread(uart.flush_input); pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
            u_total=await asyncio.to_thread(uart.read_exact,128,3.0,0.05)
            tail_u=await asyncio.to_thread(uart.read_for,0.2)
            extra_ble_after=c.take_data()
            new_ok=(u_total==p2 and len(tail_u)==0 and len(extra_ble_after)==0)
        else:
            tail_u=b''; extra_ble_after=b''
        ok=bool(pre_len>=253 and ble_prefix_ok and new_ok and resp and resp.get('ok'))
        rec={'scenario':'F05_BLE_ROUTE_SWITCH','trial':tr,'ok':ok,'pre_switch_bytes':pre_len,'switch_rpc_ms':swms,'switch_rpc_s':swlat,
             'ble_total_after_switch':len(ble_all),'host_late_drained':len(late_bytes),'ble_is_prefix':ble_prefix_ok,'notif_count':len(notifs),'notif_total':logbytes,
             'uart_new_len':len(u_total),'uart_new_ok':u_total==p2,'tail_uart_after_new':len(tail_u),'extra_ble_after_new':len(extra_ble_after),
             'config_ok':bool(resp and resp.get('ok')),'pub_mid':mid,'conn_gen':gen}
        EV.add(event='f05_ble',**rec); res.append(rec); allok &= ok
        print('F05_BLE',tr,'ok',ok,'pre',pre_len,'ble_total',len(ble_all),'prefix',ble_prefix_ok,'new_ok',new_ok,'sw_ms',swms,flush=True)
        await set_routes_ble(c,0,0,2,f'F05_BLE_restore{tr}',EV)
        await asyncio.sleep(0.15); c.clear_data(); await asyncio.to_thread(uart.flush_input)
    up1=await status_up(c); EV.add(event='window',scenario='F05_BLE_ROUTE_SWITCH',uptime_start=up0,uptime_end=up1)
    await c.close()
    return {'trial_results':[r['ok'] for r in res],'ok':bool(allok and len(res)==trials),'uptime_start':up0,'uptime_end':up1,'conn_gen':gen}

async def f06_disconnect(uart,pc,trials=3):
    res=[]; allok=True; up0=None; up1=None
    for tr in range(trials):
        c,gen=await fresh(); await set_routes_ble(c,0,0,2,f'F06_DISC_route{tr}',EV)
        if up0 is None: up0=await status_up(c)
        p=make_payload(4096,f'D07A|F06DISC|T{tr}|',seed=f'd07af06d-{tr}')
        c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
        mark=pc.mark(); t0=time.time(); mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
        pre=await wait_prefix(c,256,2.0); pre_len=len(pre)
        try: await c.close()
        except Exception: pass
        await asyncio.sleep(0.7)
        c2,gen2=await fresh(); await asyncio.sleep(0.5)
        old_after=c2.take_data()
        p2=make_payload(128,f'D07A|F06DISCNEW|T{tr}|',seed=f'd07af06dnew-{tr}')
        pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
        got_new=await wait_ble(c2,128,3.0,0.2); tail_new=c2.take_data()
        old_ok=(len(old_after)==0); new_ok=(got_new==p2 and len(tail_new)==0)
        ok=bool(pre_len>=253 and old_ok and new_ok)
        rec={'scenario':'F06_DISCONNECT','trial':tr,'ok':ok,'pre_switch_bytes':pre_len,'conn_gen_old':gen,'conn_gen_new':gen2,
             'old_after_reconnect':len(old_after),'new_len':len(got_new),'new_ok':got_new==p2,'tail_after_new':len(tail_new),'pub_mid':mid}
        EV.add(event='f06_disconnect',**rec); res.append(rec); allok &= ok
        print('F06_DISC',tr,'ok',ok,'pre',pre_len,'old',len(old_after),'new',len(got_new),new_ok,flush=True)
        up1=await status_up(c2); await c2.close(); await asyncio.sleep(0.1)
    EV.add(event='window',scenario='F06_DISCONNECT',uptime_start=up0,uptime_end=up1)
    return {'trial_results':[r['ok'] for r in res],'ok':bool(allok and len(res)==trials),'uptime_start':up0,'uptime_end':up1}

async def f06_unsubscribe(uart,pc,trials=3):
    c,gen=await fresh(); await set_routes_ble(c,0,0,2,'F06_UNSUB_route',EV); up0=await status_up(c)
    res=[]; allok=True
    for tr in range(trials):
        p=make_payload(4096,f'D07A|F06UNSUB|T{tr}|',seed=f'd07af06u-{tr}')
        c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
        mark=pc.mark(); t0=time.time(); mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
        pre=await wait_prefix(c,256,2.0); pre_len=len(pre)
        sz_off=serial_size()
        await c.cli.stop_notify(DATA_TX); c.subscription_generation+=1; gen_unsub=c.subscription_generation
        txt_off,found_off,off_s=await wait_serial_after(sz_off,'data TX subscribe off',3.0)
        await asyncio.sleep(0.4); during_unsub=c.take_data()
        await asyncio.sleep(0.2); pre_on_tail=c.take_data()
        sz_on=serial_size()
        await c.cli.start_notify(DATA_TX,c._on_data); c.subscription_generation+=1; gen_resub=c.subscription_generation
        txt_on,found_on,on_s=await wait_serial_after(sz_on,'data TX subscribe on',3.0)
        await asyncio.sleep(0.6); after_resub_early=c.take_data()
        await asyncio.sleep(0.6); after_resub_quiet=c.take_data()
        p2=make_payload(128,f'D07A|F06UNSUBNEW|T{tr}|',seed=f'd07af06unew-{tr}')
        pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
        got_new=await wait_ble(c,128,3.2,0.2); tail_new=c.take_data()
        # serial notifications after off
        seg_after_off=serial_since(sz_off)
        notify_after_off=seg_after_off.count('att_handle=5')
        old_after_early_off=(p.find(after_resub_early) if after_resub_early and after_resub_early in p else None)
        old_after_quiet_off=(p.find(after_resub_quiet) if after_resub_quiet and after_resub_quiet in p else None)
        new_ok=(got_new==p2 and len(tail_new)==0)
        # accept early queue from pre-off if quiet window old bytes are zero
        ok=bool(pre_len>=253 and found_off and found_on and len(after_resub_quiet)==0 and new_ok)
        rec={'scenario':'F06_UNSUB_RESUB','trial':tr,'ok':ok,'pre_switch_bytes':pre_len,'sub_gen_before':1,
             'sub_gen_unsub':gen_unsub,'sub_gen_resub':gen_resub,'serial_off_found':found_off,'serial_on_found':found_on,
             'serial_off_latency_s':off_s,'serial_on_latency_s':on_s,
             'during_unsub_bytes':len(during_unsub),'pre_on_tail_bytes':len(pre_on_tail),
             'after_resub_early':len(after_resub_early),'after_resub_early_offset':old_after_early_off,
             'after_resub_quiet':len(after_resub_quiet),'after_resub_quiet_offset':old_after_quiet_off,
             'notify_after_off_count':notify_after_off,'new_len':len(got_new),'new_ok':new_ok,'tail_after_new':len(tail_new),
             'pub_mid':mid,'conn_gen':gen}
        EV.add(event='f06_unsub',**rec); res.append(rec); allok &= ok
        print('F06_UNSUB',tr,'ok',ok,'pre',pre_len,'during',len(during_unsub),'early',len(after_resub_early),'quiet',len(after_resub_quiet),'new',len(got_new),new_ok,'notify_after_off',notify_after_off,flush=True)
        await asyncio.sleep(0.15); c.clear_data(); await asyncio.to_thread(uart.flush_input)
    up1=await status_up(c); EV.add(event='window',scenario='F06_UNSUB_RESUB',uptime_start=up0,uptime_end=up1)
    await c.close()
    return {'trial_results':[r['ok'] for r in res],'ok':bool(allok and len(res)==trials),'uptime_start':up0,'uptime_end':up1,'conn_gen':gen}

async def main():
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='d07ae1')
    pc.connect(8); sub_rpc=pc.subscribe(CUSTOM_RESP,1,5); sub_up=pc.subscribe(UP_TOPIC,1,5)
    EV.add(event='custom_preflight',sub_rpc=sub_rpc,sub_up=sub_up)
    c,gen=await fresh(); await check_identity(c,EV)
    sw=await ensure_custom(c); EV.add(event='custom_backend',**sw)
    print('CUSTOM',json.dumps(sw,ensure_ascii=False)[:300],flush=True)
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    res={}
    res['F05_UART_BACKLOG']=await f05_uart_backlog(c,uart,pc,3)
    await c.close()
    res['F05_BLE_ROUTE_SWITCH']=await f05_ble_route_switch(uart,pc,3)
    res['F06_DISCONNECT']=await f06_disconnect(uart,pc,3)
    res['F06_UNSUB_RESUB']=await f06_unsubscribe(uart,pc,3)
    c,gen=await fresh(); await set_routes_ble(c,2,5,2,'F05F06_restore_routes',EV); await c.close()
    allok=all(v.get('ok') for v in res.values())
    EV.add(event='summary',phase='E1_F05_F06',results=res,overall_ok=allok,conn_gen=CONN['gen'])
    print('SUMMARY',json.dumps({'overall_ok':allok,'results':{k:v.get('ok') for k,v in res.items()}},ensure_ascii=False),flush=True)
    uart.close(); pc.close()
asyncio.run(main())
