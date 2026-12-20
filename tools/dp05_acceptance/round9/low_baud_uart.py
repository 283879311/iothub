import asyncio, sys, json, time
from bleak import BleakClient
sys.path.insert(0, '/tmp/dp07b-20261220')
from dp07a_lib import *
EV=Evidence('/tmp/dp07b-20261220/evidence/B_low_baud.jsonl', reset=True)
BAUDS=[(300,180.0),(1200,60.0),(2400,40.0),(115200,10.0)]

async def reconnect_after_reboot(old_c, max_wait=45.0):
    t0=time.time()
    while time.time()-t0<8.0 and old_c.cli.is_connected:
        await asyncio.sleep(0.1)
    if old_c.cli.is_connected:
        raise RuntimeError('BLE did not drop after uart config.set')
    try: await old_c.close()
    except Exception: pass
    deadline=time.time()+max_wait; attempts=0; last=None
    while time.time()<deadline:
        attempts+=1
        try:
            cli=BleakClient(env('IOTHUB_BLE_ADDR',required=True), timeout=5)
            await cli.connect()
            c=BleClient(cli, env('IOTHUB_BLE_ADDR',required=True))
            await cli.start_notify(CMD_TX,c._on_cmd); await cli.start_notify(DATA_TX,c._on_data)
            await asyncio.sleep(0.15); await c.login()
            return c,attempts,None
        except Exception as e:
            last=f'{type(e).__name__}: {e}'
            await asyncio.sleep(0.4)
    raise RuntimeError(f'BLE reconnect failed: {last}')

async def wait_mqtt_custom(c,timeout=35):
    t0=time.time(); last=None
    while time.time()-t0<timeout:
        st=await c.v1('device.status',{},timeout=10); cf=await c.v1('config.get',{'domains':['mqtt']},timeout=10)
        mq=(cf.get('data') or {}).get('mqtt') or {}; md=(st.get('data') or {}).get('mqtt') or {}
        last=(mq,md,st)
        if mq.get('mqtt_backend')=='custom' and mq.get('mqtt_port')==1883 and md.get('connected') is True:
            return True,mq,md,st
        await asyncio.sleep(0.5)
    return False,(last[0] if last else None),(last[1] if last else None),(last[2] if last else None)

def snapshots_since(mark):
    txt=serial_since(mark)
    out={}
    for m in re.finditer(r'I \((\d+)\) diag: pipe\[(\d)\] rx=(\d+) peak=(\d+) overrun=(\d+) tx=(\d+) drop=(\d+) busy_timeout=(\d+)',txt):
        out[int(m.group(2))]={'dev_ms':int(m.group(1)),'rx':int(m.group(3)),'peak':int(m.group(4)),'overrun':int(m.group(5)),'tx':int(m.group(6)),'drop':int(m.group(7)),'busy_timeout':int(m.group(8))}
    return out

async def wait_snapshot_after_dev(mark, uptime_ms, timeout=40):
    dl=time.time()+timeout
    while time.time()<dl:
        s=snapshots_since(mark)
        if all(p in s for p in (0,1,2)) and min(s[p]['dev_ms'] for p in (0,1,2))>uptime_ms:
            return s
        await asyncio.sleep(0.5)
    return None

async def main():
    # Preflight custom broker
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='d07blow')
    pc.connect(8); sub_rpc=pc.subscribe(CUSTOM_RESP,1,5); sub_up=pc.subscribe(UP_TOPIC,1,5)
    EV.add(event='custom_preflight',sub_rpc=sub_rpc,sub_up=sub_up)
    c=await open_session(); await check_identity(c,EV)
    sw=await ensure_custom(c); EV.add(event='custom_backend',**sw)
    await set_routes_ble(c,0,0,1,'LOW_BAUD_route_mqtt_to_uart',EV)
    results=[]
    for baud,timeout_s in BAUDS:
        mark=serial_size()
        cfg_before=await c.v1('config.get',{'domains':['uart']},timeout=15)
        pre_up=await status_up(c)
        patch={'uart_baudrate':baud,'uart_data_bits':8,'uart_stop_bits':1,'uart_parity_mode':'none'}
        r=await c.v1('config.set',{'patch':patch},timeout=20)
        rd=r.get('data') if isinstance(r.get('data'),dict) else None
        set_ok=bool(r.get('ok') and isinstance(rd,dict) and rd.get('saved') is True and rd.get('effect')=='reboot' and rd.get('applied') is False and rd.get('restart_required') is True)
        EV.add(event='uart_set',baud=baud,response=mask(r),set_ok=set_ok)
        print('SET',baud,'ok',set_ok,json.dumps(mask(r),ensure_ascii=False)[:240],flush=True)
        if not set_ok:
            results.append({'baud':baud,'ok':False,'stage':'config_set','response':mask(r)}); break
        c,attempts,_=await reconnect_after_reboot(c)
        ok_mq,mq,md,stx=await wait_mqtt_custom(c,timeout=35)
        st=await c.v1('device.status',{},timeout=15); d=st.get('data') or {}
        cfg=await c.v1('config.get',{'domains':['uart']},timeout=15)
        ua=(cfg.get('data') or {}).get('uart') or {}
        rt=await get_uart_runtime(c)
        frame,reason=uart_matches_saved_active(ua,rt.get('active'),baud,8,'none',1,'8N1')
        rt_ok=bool(rt.get('runtime_available') and rt.get('driver_installed') and frame and rt.get('last_apply_error')=='')
        saved_ok=bool(ua.get('uart_baudrate')==baud and ua.get('uart_data_bits')==8 and ua.get('uart_stop_bits')==1 and ua.get('uart_parity_mode')=='none' and ua.get('uart_rx_gpio')==18 and ua.get('uart_tx_gpio')==17)
        EV.add(event='after_reboot',baud=baud,reconnect_attempts=attempts,pre_uptime=pre_up,post_uptime=d.get('uptime_ms'),reset_reason=d.get('reset_reason'),
               saved_uart=ua,uart_runtime={k:rt.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},
               saved_ok=saved_ok,rt_ok=rt_ok,frame_reason=reason,mqtt_connected=ok_mq,mqtt=mask_net(mq or {}))
        if not (saved_ok and rt_ok and ok_mq):
            print('POST_REBOOT_FAIL',baud,saved_ok,rt_ok,ok_mq,reason,flush=True)
            results.append({'baud':baud,'ok':False,'stage':'after_reboot','saved_ok':saved_ok,'rt_ok':rt_ok,'mqtt_connected':ok_mq}); break
        # collect baseline snapshot after boot (first diag at ~1.5s)
        baseline=await wait_snapshot_after_dev(mark, 0, timeout=10)
        # Host UART at requested rate
        uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); platform_err=None
        try:
            uart.configure(baud,8,'none',1)
        except Exception as e:
            platform_err=f'{type(e).__name__}: {e}'
        if platform_err:
            EV.add(event='host_uart_error',baud=baud,error=platform_err)
            print('HOST_UART_UNSUPPORTED',baud,platform_err,flush=True)
            results.append({'baud':baud,'ok':False,'stage':'host_uart_configure','platform_error':platform_err}); uart.close(); continue
        try:
            p=make_payload(4096,f'D07B|LOW|{baud}|',seed=f'd07blow-{baud}')
            await asyncio.to_thread(uart.flush_input); c.clear_data(); await asyncio.sleep(0.05)
            marku=pc.mark(); t0=time.monotonic()
            pc.publish(DOWN_TOPIC,p,qos=1,timeout=8)
            got=await asyncio.to_thread(uart.read_exact,4096,timeout_s,0.5)
            el=round(time.monotonic()-t0,3)
            await asyncio.sleep(0.5); tail=await asyncio.to_thread(uart.read_for,0.5)
            extra_ble=c.take_data(); await asyncio.sleep(0.1); extra_ble+=c.take_data()
            up=b''.join(m['payload'] for m in pc.since(marku) if m['topic']==UP_TOPIC)
            end_dev=await status_up(c)
            post=await wait_snapshot_after_dev(mark,end_dev,timeout=40)
            delta=pipe_delta(baseline,post) if baseline and post else None
            stats_ok=bool(delta and delta.get('0',{}).get('tx')==4096 and delta.get('0',{}).get('drop')==0 and delta.get('0',{}).get('busy_timeout')==0 and delta.get('2',{}).get('rx')==4096)
            data_ok=(got==p and len(tail)==0 and len(extra_ble)==0 and len(up)==0)
            ok=bool(data_ok and stats_ok)
            rec={'event':'low_baud_round','baud':baud,'ok':ok,'timeout_s':timeout_s,'elapsed_s':el,'theory_s':round(4096*10/baud,2),
                 'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),'first_diff':first_diff(p,got),
                 'tail_uart':len(tail),'extra_ble':len(extra_ble),'extra_up':len(up),
                 'baseline_snapshot':baseline,'post_snapshot':post,'pipe_delta':delta,'stats_ok':stats_ok,
                 'saved_active_ok':bool(saved_ok and rt_ok),'mqtt_connected':ok_mq}
            EV.add(**rec); results.append(rec)
            print('LOW',baud,'ok',ok,'got',len(got),'fd',rec['first_diff'],'elapsed',el,'theory',rec['theory_s'],'data_ok',data_ok,'stats_ok',stats_ok,'delta',delta,flush=True)
            if not ok: break
        finally:
            uart.close()
        await asyncio.sleep(0.2)
    # restore routes & verify UART 115200
    await set_routes_ble(c,2,5,2,'LOW_BAUD_restore_routes',EV)
    cfg=await c.v1('config.get',{'domains':['uart']},timeout=15); ua=(cfg.get('data') or {}).get('uart') or {}
    rt=await get_uart_runtime(c)
    frame,reason=uart_matches_saved_active(ua,rt.get('active'),115200,8,'none',1,'8N1')
    final_ok=bool(ua.get('uart_baudrate')==115200 and frame and rt.get('runtime_available'))
    allok=bool(len(results)==4 and all(r.get('ok') for r in results) and final_ok)
    EV.add(event='summary',phase='B_low_baud',overall_ok=allok,results=[{'baud':r.get('baud'),'ok':r.get('ok'),'stage':r.get('stage'),'elapsed_s':r.get('elapsed_s'),'first_diff':r.get('first_diff'),'stats_ok':r.get('stats_ok')} for r in results],final_uart_restored=final_ok)
    print('SUMMARY',json.dumps({'overall_ok':allok,'final_uart_restored':final_ok,'results':[{'baud':r.get('baud'),'ok':r.get('ok'),'stage':r.get('stage')} for r in results]},ensure_ascii=False),flush=True)
    pc.close(); await c.close()
asyncio.run(main())
