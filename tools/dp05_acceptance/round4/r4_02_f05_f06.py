import asyncio,sys,json,time,os
sys.path.insert(0,'/tmp/dp06a-r4')
from r3lib import *
EV=Evidence('/tmp/dp06a-r4/evidence/r4_02_f05_f06.jsonl',reset=True)
CONN={'gen':0}
async def fresh():
    c=await open_session(); await c.login(); CONN['gen']+=1
    return c,CONN['gen']
def read_n_stop(uart,n,timeout=1.0):
    out=bytearray(); dl=time.time()+timeout
    while time.time()<dl and len(out)<n:
        b=uart.ser.read(min(4096,n-len(out)))
        if b: out.extend(b)
        else: time.sleep(0.002)
    return bytes(out)
def drain_uart(uart,duration=1.5,idle=0.25):
    end=time.time()+duration; last=time.time(); out=bytearray()
    while time.time()<end:
        b=uart.ser.read(4096)
        if b: out.extend(b); last=time.time()
        elif time.time()-last>idle: break
        else: time.sleep(0.002)
    return bytes(out)
async def mqtt_rpc(pc,req,timeout=5):
    mark=pc.mark(); t0=time.time(); pc.publish(CUSTOM_RPC,json.dumps(req,separators=(',',':')),qos=1,timeout=5)
    dl=time.time()+timeout; resp=None; cnt=0
    while time.time()<dl:
        msgs=[m for m in pc.since(mark) if m['topic']==CUSTOM_RESP]
        for m in msgs:
            try: obj=json.loads(m['payload'].decode())
            except Exception: continue
            if str(obj.get('id'))==str(req.get('id')): resp=obj; break
        if resp is not None:
            await asyncio.sleep(0.05); cnt=len([m for m in pc.since(mark) if m['topic']==CUSTOM_RESP]); break
        await asyncio.sleep(0.01)
    return resp,cnt,round(time.time()-t0,3)
async def status_up(c):
    st=await c.v1('device.status',{},timeout=12); return (st.get('data') or {}).get('uptime_ms')
async def wait_ble(c,n,timeout=5.0,tail=0.25):
    dl=time.time()+timeout
    while time.time()<dl and len(c.data_buf)<n:
        await asyncio.sleep(0.002)
    await asyncio.sleep(tail)
    return c.take_data()
async def wait_prefix(c,n=256,timeout=2.0):
    dl=time.time()+timeout
    while time.time()<dl and len(c.data_buf)<n:
        await asyncio.sleep(0.001)
    return bytes(c.data_buf)
def notif_brief(c,lm,t0):
    out=[]; off=0
    for x in c.data_log_since(lm):
        out.append({'dt_ms':round((x['t']-t0)*1000,2),'len':x['len'],'offset':off,'sha256':sha256(x['data'])[:16]})
        off+=x['len']
    return out,off

async def f05_uart_backlog(c,uart,pc,trials=3):
    up0=await status_up(c); res=[]; allok=True
    for tr in range(trials):
        rid=f'r4-f05-set-{tr}-{int(time.time()*1000)}'
        r0,_,_=await mqtt_rpc(pc,{'id':rid,'version':'1.0','cmd':'config.set','args':{'patch':{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':1}}})
        if not (r0 and r0.get('ok')): res.append({'trial':tr,'ok':False,'error':'route_before_failed'}); allok=False; break
        await asyncio.sleep(0.1)
        p=make_payload(4096,f'R4|F05UART|T{tr}|',seed=f'r4f05u-{tr}')
        await asyncio.to_thread(uart.flush_input); c.clear_data(); mark=pc.mark(); t0=time.time()
        mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
        head=read_n_stop(uart,256,1.0)
        tsw=time.time(); rid2=f'r4-f05-sw-{tr}-{int(time.time()*1000)}'
        resp,_,swlat=await mqtt_rpc(pc,{'id':rid2,'version':'1.0','cmd':'config.set','args':{'patch':{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':2}}})
        swms=round((time.time()-tsw)*1000,1)
        rest=drain_uart(uart,1.5,0.25); total=head+rest
        await asyncio.sleep(0.4); stale_ble=c.take_data(); extra_u=await asyncio.to_thread(uart.read_for,0.05)
        up=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
        prefix_ok=(len(head)==256 and len(total)<=len(p) and p.startswith(total) and len(extra_u)==0)
        stale_ok=(len(stale_ble)==0); new_ok=False; got_new=b''
        if resp and resp.get('ok'):
            p2=make_payload(128,f'R4|F05UARTNEW|T{tr}|',seed=f'r4f05unew-{tr}')
            pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5); got_new=await wait_ble(c,128,3.0,0.15); new_ok=(got_new==p2)
        ok=bool(prefix_ok and stale_ok and new_ok and resp and resp.get('ok'))
        rec={'scenario':'F05_UART_BACKLOG','trial':tr,'ok':ok,'switch_rpc_ms':swms,'switch_rpc_s':swlat,'head_len':len(head),
             'uart_total':len(total),'uart_is_prefix':prefix_ok,'extra_uart':len(extra_u),'stale_ble':len(stale_ble),
             'new_ble_ok':new_ok,'new_ble_len':len(got_new),'extra_up':len(up),'pub_mid':mid,'config_ok':bool(resp and resp.get('ok'))}
        EV.add(event='f05_uart',**rec); res.append(rec); allok &= ok
        print('F05_UART',tr,'ok',ok,'uart',len(total),'prefix',prefix_ok,'stale_ble',len(stale_ble),'sw_ms',swms)
    up1=await status_up(c)
    EV.add(event='window',scenario='F05_UART_BACKLOG',uptime_start=up0,uptime_end=up1)
    return {'trial_results':[r['ok'] for r in res],'ok':bool(allok and len(res)==trials),'uptime_start':up0,'uptime_end':up1}

async def f05_ble_route_switch(uart,pc,trials=3):
    c,gen=await fresh(); await set_routes(c,0,0,2,EV,'R4_F05_BLE_route'); up0=await status_up(c)
    res=[]; allok=True
    for tr in range(trials):
        p=make_payload(4096,f'R4|F05BLE|T{tr}|',seed=f'r4f05b-{tr}')
        c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input); mark=pc.mark(); t0=time.time()
        mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
        pre=await wait_prefix(c,256,2.0); pre_len=len(pre)
        tsw=time.time(); rid=f'r4-f05b-sw-{tr}-{int(time.time()*1000)}'
        resp,_,swlat=await mqtt_rpc(pc,{'id':rid,'version':'1.0','cmd':'config.set','args':{'patch':{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':1}}})
        swms=round((time.time()-tsw)*1000,1)
        await asyncio.sleep(0.8); ble_all=c.take_data(); notifs,logbytes=notif_brief(c,lm,t0)
        ble_prefix_ok=(len(ble_all)<=len(p) and p.startswith(ble_all))
        # new marker via new route to UART
        new_ok=False; u_total=b''; p2=make_payload(128,f'R4|F05BLENEW|T{tr}|',seed=f'r4f05bnew-{tr}')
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
             'ble_total_after_switch':len(ble_all),'ble_is_prefix':ble_prefix_ok,'notif_count':len(notifs),'notif_total':logbytes,
             'uart_new_len':len(u_total),'uart_new_ok':u_total==p2,'tail_uart_after_new':len(tail_u),'extra_ble_after_new':len(extra_ble_after),
             'config_ok':bool(resp and resp.get('ok')),'pub_mid':mid,'conn_gen':gen}
        EV.add(event='f05_ble',**rec); res.append(rec); allok &= ok
        print('F05_BLE',tr,'ok',ok,'pre',pre_len,'ble_total',len(ble_all),'prefix',ble_prefix_ok,'new_ok',new_ok,'sw_ms',swms)
        # restore route MQTT->BLE for next trial
        await set_routes(c,0,0,2,EV,f'R4_F05_BLE_restore{tr}')
        await asyncio.sleep(0.15); c.clear_data(); await asyncio.to_thread(uart.flush_input)
    up1=await status_up(c); EV.add(event='window',scenario='F05_BLE_ROUTE_SWITCH',uptime_start=up0,uptime_end=up1)
    await c.close()
    return {'trial_results':[r['ok'] for r in res],'ok':bool(allok and len(res)==trials),'uptime_start':up0,'uptime_end':up1,'conn_gen':gen}

async def f06_disconnect(uart,pc,trials=3):
    res=[]; allok=True; up0=None; up1=None
    for tr in range(trials):
        c,gen=await fresh(); await set_routes(c,0,0,2,EV,f'R4_F06_DISC_route{tr}')
        if up0 is None: up0=await status_up(c)
        p=make_payload(4096,f'R4|F06DISC|T{tr}|',seed=f'r4f06d-{tr}')
        c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input); mark=pc.mark(); t0=time.time()
        mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
        pre=await wait_prefix(c,256,2.0); pre_len=len(pre)
        try: await c.close()
        except Exception: pass
        await asyncio.sleep(0.7)
        c2,gen2=await fresh(); await asyncio.sleep(0.5)
        old_after=c2.take_data()
        p2=make_payload(128,f'R4|F06DISCNEW|T{tr}|',seed=f'r4f06dnew-{tr}')
        pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
        got_new=await wait_ble(c2,128,3.0,0.2); tail_new=c2.take_data()
        old_ok=(len(old_after)==0); new_ok=(got_new==p2 and len(tail_new)==0)
        ok=bool(pre_len>=253 and old_ok and new_ok)
        rec={'scenario':'F06_DISCONNECT','trial':tr,'ok':ok,'pre_switch_bytes':pre_len,'conn_gen_old':gen,'conn_gen_new':gen2,
             'old_after_reconnect':len(old_after),'new_len':len(got_new),'new_ok':got_new==p2,'tail_after_new':len(tail_new),'pub_mid':mid}
        EV.add(event='f06_disconnect',**rec); res.append(rec); allok &= ok
        print('F06_DISC',tr,'ok',ok,'pre',pre_len,'old',len(old_after),'new',len(got_new),new_ok)
        up1=await status_up(c2); await c2.close(); await asyncio.sleep(0.1)
    EV.add(event='window',scenario='F06_DISCONNECT',uptime_start=up0,uptime_end=up1)
    return {'trial_results':[r['ok'] for r in res],'ok':bool(allok and len(res)==trials),'uptime_start':up0,'uptime_end':up1}

async def f06_unsubscribe(uart,pc,trials=3):
    c,gen=await fresh(); await set_routes(c,0,0,2,EV,'R4_F06_UNSUB_route'); up0=await status_up(c)
    res=[]; allok=True
    for tr in range(trials):
        p=make_payload(4096,f'R4|F06UNSUB|T{tr}|',seed=f'r4f06u-{tr}')
        c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input); mark=pc.mark(); t0=time.time()
        mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
        pre=await wait_prefix(c,256,2.0); pre_len=len(pre)
        await c.cli.stop_notify(DATA_TX); c.subscription_generation+=1; gen_unsub=c.subscription_generation
        await asyncio.sleep(0.35)
        during_unsub=c.take_data()
        c.clear_data(); lm2=c.data_log_mark()
        await c.cli.start_notify(DATA_TX,c._on_data); c.subscription_generation+=1; gen_resub=c.subscription_generation
        await asyncio.sleep(0.5)
        old_resumed=c.take_data()
        p2=make_payload(128,f'R4|F06UNSUBNEW|T{tr}|',seed=f'r4f06unew-{tr}')
        pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
        got_new=await wait_ble(c,128,3.0,0.2); tail_new=c.take_data()
        old_ok=(len(old_resumed)==0); new_ok=(got_new==p2 and len(tail_new)==0)
        ok=bool(pre_len>=253 and old_ok and new_ok)
        rec={'scenario':'F06_UNSUB_RESUB','trial':tr,'ok':ok,'pre_switch_bytes':pre_len,'sub_gen_before':1,
             'sub_gen_unsub':gen_unsub,'sub_gen_resub':gen_resub,'during_unsub_bytes':len(during_unsub),
             'old_after_resub':len(old_resumed),'new_len':len(got_new),'new_ok':got_new==p2,'tail_after_new':len(tail_new),
             'pub_mid':mid,'conn_gen':gen}
        EV.add(event='f06_unsub',**rec); res.append(rec); allok &= ok
        print('F06_UNSUB',tr,'ok',ok,'pre',pre_len,'old',len(old_resumed),'new',len(got_new),new_ok)
        # restore route state and clear
        await asyncio.sleep(0.15); c.clear_data(); await asyncio.to_thread(uart.flush_input)
    up1=await status_up(c); EV.add(event='window',scenario='F06_UNSUB_RESUB',uptime_start=up0,uptime_end=up1)
    await c.close()
    return {'trial_results':[r['ok'] for r in res],'ok':bool(allok and len(res)==trials),'uptime_start':up0,'uptime_end':up1,'conn_gen':gen}

async def main():
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'),int(env('IOTHUB_CUSTOM_PORT','1883')),name='r4f05'); pc.connect(8)
    pc.subscribe(UP_TOPIC,1,5); pc.subscribe(CUSTOM_RESP,1,5)
    c,gen=await fresh()
    res={}
    res['F05_UART_BACKLOG']=await f05_uart_backlog(c,uart,pc,3)
    await c.close()
    res['F05_BLE_ROUTE_SWITCH']=await f05_ble_route_switch(uart,pc,3)
    res['F06_DISCONNECT']=await f06_disconnect(uart,pc,3)
    res['F06_UNSUB_RESUB']=await f06_unsubscribe(uart,pc,3)
    c,gen=await fresh(); await set_routes(c,2,5,2,EV,'R4_F05F06_restore_routes'); await c.close()
    EV.add(event='summary',phase='R4_F05_F06',results=res,conn_gen=CONN['gen'])
    print('SUMMARY',json.dumps(res,ensure_ascii=False))
    uart.close(); pc.close()
asyncio.run(main())
