import asyncio, sys, json, time
sys.path.insert(0, '/tmp/dp07a-r2-20261220')
from dp07a_lib import *
EV=Evidence('/tmp/dp07a-r2-20261220/evidence/E3c_cr02_idle_other.jsonl', reset=True)

async def set_route_rpc(pc,u,b,m,label):
    await asyncio.sleep(0.3)
    req={'id':f'r2-cr02-{label}-{int(time.time()*1000)}','version':'1.0','cmd':'config.set','args':{'patch':{'data_route_uart1':u,'data_route_ble':b,'data_route_mqtt':m}}}
    resp,cnt,lat=await mqtt_rpc(pc,req,5)
    ok=bool(resp and resp.get('ok'))
    EV.add(event='route_rpc',label=label,want=[u,b,m],response=mask(resp),latency_s=lat,response_count=cnt,ok=ok)
    if not ok: raise RuntimeError(f'route rpc {label} failed: {mask(resp)}')
    return resp,lat

async def cr02_idle(c,uart,pc,trials=3):
    out=[]; allok=True
    for tr in range(trials):
        await set_routes_ble(c,2,0,0,f'R2_CR02_IDLE_{tr}_before_ble',EV)
        await asyncio.sleep(0.5)
        resp1,lat1=await set_route_rpc(pc,4,0,0,f'idle{tr}_to_mqtt')
        await asyncio.sleep(0.5)
        p=make_payload(128,f'R2|CR02IDLE|MQTT|T{tr}|',seed=f'd07ar2idlem-{tr}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02); mark=pc.mark()
        t0=time.time(); await asyncio.to_thread(uart.write,p)
        got,msgs=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,128,4.0,mark,0.1)
        dt=round((time.time()-t0)*1000,1)
        await asyncio.sleep(0.15); extra_b=c.take_data(); extra_u=await asyncio.to_thread(uart.read_for,0.05)
        m_ok=(got==p and len(extra_b)==0 and len(extra_u)==0)
        resp2,lat2=await set_route_rpc(pc,2,0,0,f'idle{tr}_to_ble')
        await asyncio.sleep(0.5)
        p2=make_payload(128,f'R2|CR02IDLE|BLE|T{tr}|',seed=f'd07ar2idleb-{tr}')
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

async def cr02_other(c,uart,pc,trials=3):
    out=[]; allok=True
    for tr in range(trials):
        await set_routes_ble(c,2,0,0,f'R2_CR02_OTHER_{tr}_before',EV)
        await asyncio.sleep(0.1)
        p=make_payload(728,f'R2|CR02OTHER|T{tr}|',seed=f'd07ar2other-{tr}')
        c.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02); mark=pc.mark()
        wtask=asyncio.create_task(asyncio.to_thread(uart.write,p))
        await asyncio.sleep(0.005)
        tsw=time.time(); r=await fast_config_set(c,{'data_route_uart1':2,'data_route_ble':0,'data_route_mqtt':1}); sw_ms=round((time.time()-tsw)*1000,1)
        await wtask
        await asyncio.sleep(0.5); got=c.take_data(); await asyncio.sleep(0.2); tail=c.take_data(); got+=tail
        up=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
        full_ok=(got==p and len(up)==0)
        await asyncio.sleep(0.1); c.clear_data(); await asyncio.to_thread(uart.flush_input)
        p2=make_payload(128,f'R2|CR02OTHERNEW|T{tr}|',seed=f'd07ar2othernew-{tr}')
        await asyncio.to_thread(uart.write,p2)
        got2=await wait_ble(c,128,3.0,0.15); tail2=c.take_data()
        new_ok=(got2==p2 and len(tail2)==0)
        ok=bool(r.get('ok') and full_ok and new_ok)
        rec={'scenario':'CR02_OTHER_SOURCE_CHANGE','trial':tr,'ok':ok,'switch_ms':sw_ms,'full_728_len':len(got),'full_728_exact':got==p,'full_728_sha256':sha256(got),
             'sent_sha256':sha256(p),'extra_up':len(up),'new_ble_len':len(got2),'new_ble_ok':got2==p2,'new_ble_tail':len(tail2)}
        EV.add(event='cr02_other',**rec); out.append(rec); allok &= ok
        print('CR02_OTHER',tr,'ok',ok,'len',len(got),got==p,'new',got2==p2,flush=True)
        await asyncio.sleep(0.2)
        await set_routes_ble(c,2,0,0,f'R2_CR02_OTHER_{tr}_restore',EV)
    return {'trial_results':[r['ok'] for r in out],'ok':bool(allok and len(out)==trials),'trials':out}

async def main():
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='d07ar2e3c')
    pc.connect(8); sub_rpc=pc.subscribe(CUSTOM_RESP,1,5); sub_up=pc.subscribe(UP_TOPIC,1,5)
    c=await open_session(); await check_identity(c,EV); sw=await ensure_custom(c); EV.add(event='custom_backend',**sw)
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    a=await cr02_idle(c,uart,pc,3)
    b=await cr02_other(c,uart,pc,3)
    await set_routes_ble(c,2,5,2,'R2_CR02_IDLE_OTHER_restore',EV)
    ok=bool(a['ok'] and b['ok'])
    EV.add(event='summary',phase='R2_CR02_idle_other',overall_ok=ok,idle=a['ok'],other=b['ok'])
    print('SUMMARY',json.dumps({'overall_ok':ok,'idle':a['ok'],'other':b['ok']},ensure_ascii=False),flush=True)
    uart.close(); pc.close(); await c.close()
asyncio.run(main())
