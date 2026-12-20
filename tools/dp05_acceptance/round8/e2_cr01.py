import asyncio, sys, json, time
sys.path.insert(0, '/tmp/dp07a-r2-20261220')
from dp07a_lib import *
EV=Evidence('/tmp/dp07a-r2-20261220/evidence/E2_cr01.jsonl', reset=True)

async def uart_read_async(uart,n,timeout=8.0,settle=0.1):
    return await asyncio.to_thread(uart.read_exact,n,timeout,settle)

def off_info(b,p):
    if not b: return None
    if b in p: return {'offset':p.find(b),'len':len(b),'sha256':sha256(b),'is_prefix':p.startswith(b)}
    return {'offset':None,'len':len(b),'sha256':sha256(b),'prefix8':p.startswith(b[:8])}

async def cr01_sub_scenario(c,uart,pc,after_prefix,trials=3):
    out=[]; allok=True
    for tr in range(trials):
        p=make_payload(4096,f'D07A|CR01|{"PREF" if after_prefix else "IMM"}|T{tr}|',seed=f'd07acr01-{after_prefix}-{tr}')
        c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
        mark=pc.mark(); t0=time.time()
        uart_task=asyncio.create_task(uart_read_async(uart,4096,8.0,0.1))
        info=pc.client.publish(DOWN_TOPIC,p,qos=1,retain=False)
        if after_prefix:
            pre=await wait_prefix(c,256,2.0)
        else:
            pre=b''
        sz_off=serial_size()
        await c.cli.stop_notify(DATA_TX); c.subscription_generation+=1; gen_unsub=c.subscription_generation
        off_txt,found_off,off_lat=await wait_serial_after(sz_off,'data TX subscribe off',3.0)
        await asyncio.to_thread(info.wait_for_publish,3)
        await asyncio.sleep(0.25); during=c.take_data()
        await asyncio.sleep(0.15); pre_on=c.take_data()
        sz_on=serial_size()
        await c.cli.start_notify(DATA_TX,c._on_data); c.subscription_generation+=1; gen_resub=c.subscription_generation
        on_txt,found_on,on_lat=await wait_serial_after(sz_on,'data TX subscribe on',3.0)
        await asyncio.sleep(0.6); old_early=c.take_data()
        await asyncio.sleep(0.5); old_quiet=c.take_data()
        try:
            old_uart=await asyncio.wait_for(uart_task,9.0)
        except Exception as e:
            old_uart=b''; uart_err=f'{type(e).__name__}: {e}'
        else:
            uart_err=None
        old_uart_extra=await asyncio.to_thread(uart.read_for,0.15)
        # New marker to both BLE and UART1
        p2=make_payload(128,f'D07A|CR01NEW|{"PREF" if after_prefix else "IMM"}|T{tr}|',seed=f'd07acr01new-{after_prefix}-{tr}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
        pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
        new_ble_task=asyncio.create_task(wait_ble(c,128,3.5,0.2))
        new_uart=await uart_read_async(uart,128,4.0,0.1)
        new_ble=await new_ble_task
        new_uart_tail=await asyncio.to_thread(uart.read_for,0.15)
        new_ble_tail=c.take_data()
        uart_old_ok=(old_uart==p and len(old_uart_extra)==0)
        new_both_ok=(new_ble==p2 and len(new_ble_tail)==0 and new_uart==p2 and len(new_uart_tail)==0)
        old_ble_after_ok=(len(old_quiet)==0)
        # pre_unsub bytes are a prefix of old payload if any
        pre_ok=(len(pre)<=len(p) and p.startswith(pre))
        ok=bool(found_off and found_on and uart_old_ok and new_both_ok and old_ble_after_ok and pre_ok)
        rec={'scenario':'CR01_SUB_OFF_'+('AFTER_PREFIX' if after_prefix else 'IMMEDIATE'),'trial':tr,'ok':ok,
             'pre_unsub_ble':len(pre),'pre_unsub_is_prefix':pre_ok,'serial_off_found':found_off,'serial_on_found':found_on,
             'off_latency_s':off_lat,'on_latency_s':on_lat,
             'during_unsub':len(during),'pre_on_tail':len(pre_on),'old_early':len(old_early),'old_early_info':off_info(old_early,p),
             'old_quiet':len(old_quiet),'old_quiet_info':off_info(old_quiet,p),
             'old_uart_len':len(old_uart),'old_uart_ok':uart_old_ok,'old_uart_extra':len(old_uart_extra),'uart_err':uart_err,
             'old_uart_sha256':sha256(old_uart),'sent_old_sha256':sha256(p),
             'new_ble_ok':new_ble==p2,'new_ble_len':len(new_ble),'new_ble_tail':len(new_ble_tail),
             'new_uart_ok':new_uart==p2,'new_uart_len':len(new_uart),'new_uart_tail':len(new_uart_tail),
             'pub_mid':getattr(info,'mid',None),'sub_gen_unsub':gen_unsub,'sub_gen_resub':gen_resub}
        EV.add(event='cr01_sub',**rec); out.append(rec); allok &= ok
        print('CR01_SUB',('PREF' if after_prefix else 'IMM'),tr,'ok',ok,'pre',len(pre),'during',len(during),'early',len(old_early),'quiet',len(old_quiet),'oldU',len(old_uart),uart_old_ok,'newB/U',new_ble==p2,new_uart==p2,flush=True)
        await asyncio.sleep(0.2); c.clear_data(); await asyncio.to_thread(uart.flush_input)
    return {'trial_results':[r['ok'] for r in out],'ok':bool(allok and len(out)==trials),'trials':out}

async def cr01_disconnect_fanout(uart,pc,trials=3):
    out=[]; allok=True
    for tr in range(trials):
        c=await open_session(); c.clear_data(); lm=c.data_log_mark(); await set_routes_ble(c,0,0,3,f'CR01_DISC_route{tr}',EV)
        p=make_payload(4096,f'D07A|CR01DISC|T{tr}|',seed=f'd07acr01d-{tr}')
        await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
        uart_task=asyncio.create_task(uart_read_async(uart,4096,8.0,0.1))
        info=pc.client.publish(DOWN_TOPIC,p,qos=1,retain=False)
        pre=await wait_prefix(c,256,2.0)
        await c.close()
        await asyncio.to_thread(info.wait_for_publish,3)
        await asyncio.sleep(0.6)
        c2=await open_session(); await asyncio.sleep(0.5); old_after=c2.take_data(); await asyncio.sleep(0.5); old_quiet=c2.take_data()
        try: old_uart=await asyncio.wait_for(uart_task,9.0)
        except Exception as e: old_uart=b''; uart_err=f'{type(e).__name__}: {e}'
        else: uart_err=None
        old_uart_extra=await asyncio.to_thread(uart.read_for,0.15)
        p2=make_payload(128,f'D07A|CR01DISCNEW|T{tr}|',seed=f'd07acr01dnew-{tr}')
        c2.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
        pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
        bn_task=asyncio.create_task(wait_ble(c2,128,3.5,0.2)); nu=await uart_read_async(uart,128,4.0,0.1); nb=await bn_task
        nu_tail=await asyncio.to_thread(uart.read_for,0.15); nb_tail=c2.take_data()
        old_ok=(len(old_after)==0 and len(old_quiet)==0)
        new_ok=(nb==p2 and len(nb_tail)==0 and nu==p2 and len(nu_tail)==0)
        uart_ok=(old_uart==p and len(old_uart_extra)==0)
        ok=bool(len(pre)<=len(p) and p.startswith(pre) and old_ok and uart_ok and new_ok)
        rec={'scenario':'CR01_DISCONNECT_FANOUT','trial':tr,'ok':ok,'pre_unsub_ble':len(pre),'old_after_reconnect':len(old_after),
             'old_quiet':len(old_quiet),'old_uart_len':len(old_uart),'old_uart_ok':uart_ok,'old_uart_extra':len(old_uart_extra),
             'old_uart_sha256':sha256(old_uart),'sent_old_sha256':sha256(p),'uart_err':uart_err,
             'new_ble_ok':nb==p2,'new_ble_len':len(nb),'new_uart_ok':nu==p2,'new_uart_len':len(nu),
             'new_ble_tail':len(nb_tail),'new_uart_tail':len(nu_tail)}
        EV.add(event='cr01_disconnect',**rec); out.append(rec); allok &= ok
        print('CR01_DISC',tr,'ok',ok,'pre',len(pre),'old_after',len(old_after),'quiet',len(old_quiet),'oldU',len(old_uart),uart_ok,'newB/U',nb==p2,nu==p2,flush=True)
        await c2.close(); await asyncio.sleep(0.15)
    return {'trial_results':[r['ok'] for r in out],'ok':bool(allok and len(out)==trials),'trials':out}

async def main():
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='d07acr01')
    pc.connect(8); pc.subscribe(UP_TOPIC,1,5)
    c=await open_session(); await check_identity(c,EV); await ensure_custom(c)
    await set_routes_ble(c,0,0,3,'CR01_route_fanout',EV)
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    res={}
    res['CR01_SUB_OFF_IMMEDIATE']=await cr01_sub_scenario(c,uart,pc,False,3)
    res['CR01_SUB_OFF_AFTER_PREFIX']=await cr01_sub_scenario(c,uart,pc,True,3)
    await c.close()
    res['CR01_DISCONNECT_FANOUT']=await cr01_disconnect_fanout(uart,pc,3)
    c=await open_session(); await set_routes_ble(c,2,5,2,'CR01_restore_routes',EV); await c.close()
    allok=all(v['ok'] for v in res.values())
    EV.add(event='summary',phase='E2_CR01',results={k:v['ok'] for k,v in res.items()},overall_ok=allok,
           note='Host tests cover exact MQTT fragment cutover; device tests approximate black-box subscription changes during 4096B delivery with UART fanout.')
    print('SUMMARY',json.dumps({'overall_ok':allok,'results':{k:v['ok'] for k,v in res.items()}},ensure_ascii=False),flush=True)
    uart.close(); pc.close()
asyncio.run(main())
