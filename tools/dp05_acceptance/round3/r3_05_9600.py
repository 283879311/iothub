import asyncio,sys,json,time
sys.path.insert(0,'/tmp/dp05-r3')
from r3lib import *
from r3_serial import UartRx
EV=Evidence('/tmp/dp05-r3/evidence/r3_05_9600.jsonl',reset=True)
async def set_uart_reboot(c,baud,bits,parity,stop,label):
    pre=await c.v1('device.status',{},timeout=10)
    pre_up=pre['data'].get('uptime_ms'); pre_reset=pre['data'].get('reset_reason')
    cfg_pre=await get_uart_config(c)
    patch={'uart_baudrate':baud,'uart_data_bits':bits,'uart_stop_bits':stop,'uart_parity_mode':parity}
    r=await c.v1('config.set',{'patch':patch},timeout=15)
    d=(r.get('data') or {})
    set_ok=bool(r.get('ok') and d.get('saved') is True and d.get('restart_required') is True and d.get('applied') is False)
    EV.add(event='uart_set',label=label,pre_uart=cfg_pre,response=mask(r),set_ok=set_ok,pre_uptime=pre_up,pre_reset=pre_reset)
    if not set_ok: raise RuntimeError(f'uart config.set not reboot-required: {mask(r)}')
    c2=await wait_reboot_and_reconnect(c,timeout=25)
    st=await c2.v1('device.status',{},timeout=15)
    post_up=st['data'].get('uptime_ms')
    mqtt=None
    t0=time.time()
    while time.time()-t0<20:
        st=await c2.v1('device.status',{},timeout=10)
        m=st['data'].get('mqtt') or {}
        if m.get('connected'): mqtt=m; break
        await asyncio.sleep(0.4)
    cfg=await get_uart_config(c2); rt=await get_uart_runtime(c2)
    frame=f'{bits}{parity[0].upper()}{stop}'
    match,reason=uart_matches_saved_active(cfg,rt.get('active'),baud,bits,parity,stop,frame)
    exp={'uart_baudrate':baud,'uart_data_bits':bits,'uart_stop_bits':stop,'uart_parity_mode':parity,'uart_rx_gpio':18,'uart_tx_gpio':17}
    rt_ok=bool(rt.get('runtime_available') and rt.get('driver_installed') and match and rt.get('last_apply_error')=='')
    info=await c2.v1('device.info',{},timeout=10)
    ok=bool(cfg==exp and rt_ok and mqtt and post_up is not None and pre_up is not None and post_up<pre_up)
    EV.add(event='uart_after_reboot',label=label,ok=ok,pre_uptime=pre_up,post_uptime=post_up,cfg=cfg,
           runtime={k:rt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},
           active_match=match,active_reason=reason,mqtt=mqtt,device_info=mask(info))
    print('UART set',label,ok,'baud',cfg.get('uart_baudrate'),'frame',rt.get('active',{}).get('frame'),'mqtt',bool(mqtt))
    if not ok: raise RuntimeError(f'uart reboot verify failed {label}')
    return c2

async def main():
    c=await open_session()
    c=await set_uart_reboot(c,9600,8,'none',1,'to_9600_8N1')
    res={}
    uart_port=env('IOTHUB_UART_PORT','/dev/ttyUSB1')
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'),int(env('IOTHUB_CUSTOM_PORT')),name='r39600'); pc.connect(8)
    pc.subscribe(UP_TOPIC,1,5); pc.subscribe(CUSTOM_RESP,1,5)
    # MQTT -> UART 4096 x10 at 9600
    await set_routes(c,0,0,1,EV,'9600_M2U')
    st0=await c.v1('device.status',{},timeout=10); up0=st0['data'].get('uptime_ms')
    await c.close()
    rx=UartRx(uart_port,9600,write_timeout=10)
    ok=True; rows=[]
    for r in range(10):
        p=make_payload(4096,f'R3A|M2U|9600|R{r:02d}|',seed=f'r3m2u9600-{r}')
        rx.clear(); mark=pc.mark(); t0=time.time()
        mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
        got=rx.wait_n(4096,timeout=10.0)
        allb=rx.tail_after(1.2)
        okr=(allb==p)
        rec={'dir':'MQTT->UART','round':r,'ok':okr,'sent_len':len(p),'got_len':len(got),'all_len':len(allb),
             'sent_sha256':sha256(p),'all_sha256':sha256(allb),'elapsed_s':round(time.time()-t0,2),
             'tail_bytes':len(allb)-len(got),'pub_mid':mid,
             'up_extra':len([m for m in pc.since(mark) if m['topic']==UP_TOPIC])}
        if not okr:
            d=next((i for i,(a,b) in enumerate(zip(p,allb)) if a!=b),min(len(p),len(allb)))
            rec['first_diff']=d; rec['got_in_sent']= allb in p; rec['sent_in_got']= p in allb
            if allb in p: rec['subseq_offset']=p.find(allb)
            open(f'/tmp/dp05-r3/evidence/r3_05_9600_m2u_fail{r}.bin','wb').write(allb)
        EV.add(event='round',**rec); rows.append(rec); ok &= okr
        print('9600 M2U',r,'ok',okr,'len',len(allb),'s',round(rec['elapsed_s'],2))
        if not okr: break
    res['M2U_9600_4096_x10']=bool(ok and len(rows)==10)
    rx.close()
    c=await wait_reboot_and_reconnect(c,timeout=2) if False else await open_session()
    st1=await c.v1('device.status',{},timeout=10)
    EV.add(event='uptime_window',label='9600_M2U_4096',uptime_start=up0,uptime_end=st1['data'].get('uptime_ms'))
    # UART -> MQTT 4096 x10 at 9600
    await set_routes(c,4,0,0,EV,'9600_U2M')
    st0=await c.v1('device.status',{},timeout=10); up0=st0['data'].get('uptime_ms')
    await c.close()
    uart=Uart(uart_port); uart.configure(9600,8,'none',1)
    if uart.ser: uart.ser.write_timeout=10
    ok2=True; rows2=[]
    for r in range(10):
        p=make_payload(4096,f'R3A|U2M|9600|R{r:02d}|',seed=f'r3u2m9600-{r}')
        uart.flush_input(); mark=pc.mark(); t0=time.time()
        uart.write(p)
        b,msgs=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,len(p),10.0,mark,0.2)
        allmsgs=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        b_all=b''.join(m['payload'] for m in allmsgs)
        await asyncio.sleep(1.2)
        more=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
        b_more=b''.join(m['payload'] for m in more)
        el=time.time()-t0
        tail_u=uart.read_for(0.05)
        metas=[{'t':round(m['t']-t0,3),'len':len(m['payload']),'mid':m.get('mid'),'dup':m.get('dup'),'qos':m.get('qos'),'retain':m.get('retain')} for m in more]
        okr=(b_more==p and len(tail_u)==0)
        rec={'dir':'UART->MQTT','round':r,'ok':okr,'sent_len':len(p),'got_len':len(b_more),
             'sent_sha256':sha256(p),'got_sha256':sha256(b_more),'elapsed_s':round(el,2),
             'tail_uart_bytes':len(tail_u),'up_msg_count':len(more),'up_msgs':metas,'extra_up_bytes':len(b_more)-len(p)}
        if not okr:
            rec['first_diff']=next((i for i,(a,b2) in enumerate(zip(p,b_more)) if a!=b2),min(len(p),len(b_more)))
            open(f'/tmp/dp05-r3/evidence/r3_05_9600_u2m_fail{r}.bin','wb').write(b_more)
        EV.add(event='round',**rec); rows2.append(rec); ok2 &= okr
        print('9600 U2M',r,'ok',okr,'len',len(b_more),'msgs',len(more),'s',round(rec['elapsed_s'],2))
        if not okr: break
    res['U2M_9600_4096_x10']=bool(ok2 and len(rows2)==10)
    uart.close()
    c=await open_session()
    st1=await c.v1('device.status',{},timeout=10)
    EV.add(event='uptime_window',label='9600_U2M_4096',uptime_start=up0,uptime_end=st1['data'].get('uptime_ms'))
    await set_routes(c,2,5,2,EV,'RESTORE_ROUTES_BEFORE_UART_RESTORE')
    c=await set_uart_reboot(c,115200,8,'none',1,'restore_115200_8N1')
    cfg=await c.v1('config.get',{'domains':['mqtt']},timeout=10)
    dp=await get_datapipe(c)
    res['uart_restored_115200_8N1']=True
    res['mqtt_still_custom_connected']=bool(((cfg.get('data') or {}).get('mqtt') or {}).get('connected'))
    res['routes_restored_2_5_2']=bool(dp.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp.get('effective')==dp.get('saved'))
    EV.add(event='summary',results=res)
    print('SUMMARY',json.dumps(res))
    await c.close(); pc.close()
asyncio.run(main())
