import asyncio,sys,json,time
sys.path.insert(0,'/tmp/dp06a-r4')
from r3lib import *
from r3_serial import UartRx
EV=Evidence('/tmp/dp06a-r4/evidence/r4_04_uart_mqtt.jsonl',reset=True)
async def set_uart_reboot(c,baud,bits,parity,stop,label):
    pre=await c.v1('device.status',{},timeout=10); pre_up=(pre['data'] or {}).get('uptime_ms')
    cfg_pre=await get_uart_config(c)
    patch={'uart_baudrate':baud,'uart_data_bits':bits,'uart_stop_bits':stop,'uart_parity_mode':parity}
    r=await c.v1('config.set',{'patch':patch},timeout=15); d=r.get('data') or {}
    set_ok=bool(r.get('ok') and d.get('saved') is True and d.get('restart_required') is True and d.get('applied') is False)
    EV.add(event='uart_set',label=label,pre_uart=cfg_pre,response=mask(r),set_ok=set_ok,pre_uptime=pre_up)
    if not set_ok: raise RuntimeError(f'uart config.set not reboot-required: {mask(r)}')
    c2=await wait_reboot_and_reconnect(c,timeout=25)
    st=await c2.v1('device.status',{},timeout=15); post_up=(st['data'] or {}).get('uptime_ms')
    mqtt=None; t0=time.time()
    while time.time()-t0<20:
        st=await c2.v1('device.status',{},timeout=10); m=(st['data'] or {}).get('mqtt') or {}
        if m.get('connected'): mqtt=m; break
        await asyncio.sleep(0.4)
    cfg=await get_uart_config(c2); rt=await get_uart_runtime(c2)
    frame=f'{bits}{parity[0].upper()}{stop}'
    match,reason=uart_matches_saved_active(cfg,rt.get('active'),baud,bits,parity,stop,frame)
    exp={'uart_baudrate':baud,'uart_data_bits':bits,'uart_stop_bits':stop,'uart_parity_mode':parity,'uart_rx_gpio':18,'uart_tx_gpio':17}
    rt_ok=bool(rt.get('runtime_available') and rt.get('driver_installed') and match and rt.get('last_apply_error')=='')
    ok=bool(cfg==exp and rt_ok and mqtt and post_up is not None and pre_up is not None and post_up<pre_up)
    EV.add(event='uart_after_reboot',label=label,ok=ok,pre_uptime=pre_up,post_uptime=post_up,cfg=cfg,
           runtime={k:rt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},active_match=match,active_reason=reason,mqtt=mqtt)
    print('UART set',label,ok,'baud',cfg.get('uart_baudrate'),'frame',rt.get('active',{}).get('frame'),'mqtt',bool(mqtt))
    if not ok: raise RuntimeError('uart reboot verify failed '+label)
    return c2
async def run_m2u(c,uart_port,pc,baud,rounds,timeout_s,tail_s,label):
    await set_routes(c,0,0,1,EV,label+'_M2U')
    st=await c.v1('device.status',{},timeout=10); up0=(st['data'] or {}).get('uptime_ms')
    await c.close()
    rx=UartRx(uart_port,baud,write_timeout=10)
    ok=True; rows=[]
    for r in range(rounds):
        p=make_payload(4096,f'R4|U2MREG|{baud}|{label}|R{r:02d}|',seed=f'r4m2u{baud}{label}-{r}')
        rx.clear(); mark=pc.mark(); t0=time.time()
        mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5); tpub=time.time()-t0
        got=rx.wait_n(4096,timeout_s)
        allb=rx.tail_after(tail_s)
        up=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        good=(allb==p)
        rec={'dir':'MQTT->UART','baud':baud,'round':r,'ok':good,'sent_len':len(p),'got_len':len(got),'all_len':len(allb),
             'sent_sha256':sha256(p),'all_sha256':sha256(allb),'pub_s':round(tpub,3),'elapsed_s':round(time.time()-t0,2),
             'tail_bytes':len(allb)-len(got),'extra_up':len(up),'pub_mid':mid}
        if not good:
            rec['first_diff']=next((i for i,(a,b) in enumerate(zip(p,allb)) if a!=b),min(len(p),len(allb)))
            open(f'/tmp/dp06a-r4/evidence/r4_uart_fail_{baud}_{label}_m2u_r{r}.bin','wb').write(allb)
        EV.add(event='round',**rec); rows.append(rec); ok &= good
        if r%5==0: print('UART',label,'M2U',r,'ok',good,'len',len(allb),'s',round(rec['elapsed_s'],2))
        if not good: print('FAIL M2U',baud,label,r,rec); break
    rx.close()
    c2=await open_session(); await c2.login()
    st=await c2.v1('device.status',{},timeout=10)
    EV.add(event='window',label=label+'_M2U',baud=baud,uptime_start=up0,uptime_end=(st['data'] or {}).get('uptime_ms'))
    print('M2U',baud,label,'combo',ok and len(rows)==rounds,len(rows))
    return c2,{'ok':bool(ok and len(rows)==rounds),'rounds':len(rows),'uptime_start':up0,'uptime_end':(st['data'] or {}).get('uptime_ms')}
async def run_u2m(c,uart_port,pc,baud,rounds,timeout_s,tail_s,label):
    await set_routes(c,4,0,0,EV,label+'_U2M')
    st=await c.v1('device.status',{},timeout=10); up0=(st['data'] or {}).get('uptime_ms')
    await c.close()
    uart=Uart(uart_port); uart.configure(baud,8,'none',1)
    if uart.ser: uart.ser.write_timeout=10
    ok=True; rows=[]
    for r in range(rounds):
        p=make_payload(4096,f'R4|U2MREG|{baud}|{label}|R{r:02d}|',seed=f'r4u2m{baud}{label}-{r}')
        await asyncio.to_thread(uart.flush_input); mark=pc.mark(); t0=time.time()
        await asyncio.to_thread(uart.write,p)
        b,msgs=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,len(p),timeout_s,mark,0.2)
        await asyncio.sleep(tail_s)
        allm=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]; ball=b''.join(m['payload'] for m in allm)
        tail_u=await asyncio.to_thread(uart.read_for,0.05)
        metas=[{'t':round(m['t']-t0,3),'len':len(m['payload']),'mid':m.get('mid'),'dup':bool(m.get('dup')),'qos':m.get('qos'),'retain':bool(m.get('retain'))} for m in allm]
        good=(ball==p and len(tail_u)==0)
        rec={'dir':'UART->MQTT','baud':baud,'round':r,'ok':good,'sent_len':len(p),'got_len':len(ball),'sent_sha256':sha256(p),'got_sha256':sha256(ball),'elapsed_s':round(time.time()-t0,2),'tail_uart':len(tail_u),'up_msg_count':len(allm),'up_msgs':metas,'extra_up_bytes':len(ball)-len(p)}
        if not good:
            rec['first_diff']=next((i for i,(a,b2) in enumerate(zip(p,ball)) if a!=b2),min(len(p),len(ball)))
            open(f'/tmp/dp06a-r4/evidence/r4_uart_fail_{baud}_{label}_u2m_r{r}.bin','wb').write(ball)
        EV.add(event='round',**rec); rows.append(rec); ok &= good
        if r%5==0: print('UART',label,'U2M',r,'ok',good,'len',len(ball),'msgs',len(allm),'s',round(rec['elapsed_s'],2))
        if not good: print('FAIL U2M',baud,label,r,rec); break
    uart.close(); c2=await open_session(); await c2.login()
    st=await c2.v1('device.status',{},timeout=10)
    EV.add(event='window',label=label+'_U2M',baud=baud,uptime_start=up0,uptime_end=(st['data'] or {}).get('uptime_ms'))
    print('U2M',baud,label,'combo',ok and len(rows)==rounds,len(rows))
    return c2,{'ok':bool(ok and len(rows)==rounds),'rounds':len(rows),'uptime_start':up0,'uptime_end':(st['data'] or {}).get('uptime_ms')}
async def main():
    uart_port=env('IOTHUB_UART_PORT','/dev/ttyUSB1')
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'),int(env('IOTHUB_CUSTOM_PORT','1883')),name='r4uart'); pc.connect(8); pc.subscribe(UP_TOPIC,1,5)
    c=await open_session(); await c.login()
    cfg0=await get_uart_config(c); rt0=await get_uart_runtime(c)
    EV.add(event='uart_initial',cfg=cfg0,runtime={k:rt0.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')})
    res={}
    c,m=await run_m2u(c,uart_port,pc,115200,10,5.5,1.0,'115200'); res['M2U_115200']=m
    c,u=await run_u2m(c,uart_port,pc,115200,10,5.5,1.0,'115200'); res['U2M_115200']=u
    await set_routes(c,2,5,2,EV,'R4_115200_restore_routes')
    c=await set_uart_reboot(c,9600,8,'none',1,'to_9600')
    c,m=await run_m2u(c,uart_port,pc,9600,10,10.0,1.2,'9600'); res['M2U_9600']=m
    c,u=await run_u2m(c,uart_port,pc,9600,10,10.0,1.2,'9600'); res['U2M_9600']=u
    await set_routes(c,2,5,2,EV,'R4_9600_restore_routes')
    c=await set_uart_reboot(c,115200,8,'none',1,'restore_115200')
    cfg=await c.v1('config.get',{'domains':['mqtt']},timeout=10); dp=await get_datapipe(c)
    res['uart_restored_115200_8N1']=True
    res['mqtt_custom_connected']=bool(((cfg.get('data') or {}).get('mqtt') or {}).get('connected'))
    res['routes_restored_2_5_2']=bool(dp.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp.get('effective')==dp.get('saved'))
    EV.add(event='summary',results=res); print('SUMMARY',json.dumps(res))
    await c.close(); pc.close()
asyncio.run(main())
