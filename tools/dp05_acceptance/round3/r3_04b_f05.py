import asyncio,sys,json,time
sys.path.insert(0,'/tmp/dp05-r3')
from r3lib import *
EV=Evidence('/tmp/dp05-r3/evidence/r3_04b_f05.jsonl',reset=True)
SER='/tmp/dp05-r3/evidence/serial_round3.log'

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
    mark=pc.mark(); t0=time.time()
    pc.publish(CUSTOM_RPC,json.dumps(req,separators=(',',':')),qos=1,timeout=5)
    dl=time.time()+timeout; resp=None; count=0
    while time.time()<dl:
        msgs=[m for m in pc.since(mark) if m['topic']==CUSTOM_RESP]
        for m in msgs:
            try: obj=json.loads(m['payload'].decode())
            except Exception: continue
            if str(obj.get('id'))==str(req.get('id')):
                resp=obj; break
        if resp is not None:
            await asyncio.sleep(0.05)
            count=len([m for m in pc.since(mark) if m['topic']==CUSTOM_RESP])
            break
        await asyncio.sleep(0.01)
    return resp,count,round((time.time()-t0),3)

def wait_snapshot_after(ref_dev_ms,timeout=40):
    dl=time.time()+timeout
    while time.time()<dl:
        text=open(SER,encoding='utf-8',errors='ignore').read()
        snaps={p:{} for p in (0,1,2)}
        for s in parse_pipe_lines(text): snaps[s['port']]=s
        if all(snaps[p] for p in (0,1,2)) and min(snaps[p]['dev_ms'] for p in (0,1,2))>ref_dev_ms:
            return snaps
        time.sleep(0.5)
    return None

async def main():
    c=await open_session(); await c.login()
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'),int(env('IOTHUB_CUSTOM_PORT')),name='r3f05b'); pc.connect(8)
    pc.subscribe(UP_TOPIC,1,5); pc.subscribe(CUSTOM_RESP,1,5)
    text=open(SER,encoding='utf-8',errors='ignore').read(); base=latest_pipe_snapshots(text)
    EV.add(event='baseline_snapshot',snapshots=base)
    results=[]; ok_all=True
    for trial in range(3):
        rid=f'f05-set-{trial}-{int(time.time()*1000)}'
        r0,n0,lat0=await mqtt_rpc(pc,{'id':rid,'version':'1.0','cmd':'config.set','args':{'patch':{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':1}}})
        if not (r0 and r0.get('ok')):
            print('route before fail',mask(r0)); ok_all=False; break
        await asyncio.sleep(0.1)
        p=make_payload(4096,f'F05B|STALE|T{trial}|',seed=f'f05br3-{trial}')
        uart.flush_input(); c.clear_data(); mark=pc.mark()
        mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
        head=read_n_stop(uart,256,timeout=1.0)
        t_sw=time.time()
        rid2=f'f05-sw-{trial}-{int(time.time()*1000)}'
        resp,cnt,sw_lat=await mqtt_rpc(pc,{'id':rid2,'version':'1.0','cmd':'config.set','args':{'patch':{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':2}}})
        sw_ms=round((time.time()-t_sw)*1000,1)
        rest=drain_uart(uart,duration=1.5,idle=0.25)
        total=head+rest
        await asyncio.sleep(0.4)
        stale_ble=c.take_data(); extra_u=uart.read_for(0.1)
        up=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
        prefix_ok=(len(total)<=len(p) and len(head)==256 and p.startswith(total) and len(extra_u)==0)
        stale_ok=(len(stale_ble)==0)
        p2=make_payload(128,f'F05B|NEW|T{trial}|',seed=f'f05br3new-{trial}')
        pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
        got_new=await c.wait_data(128,timeout=3.0,settle=0.1)
        new_ok=(got_new==p2)
        cfg_ok=bool(resp and resp.get('ok'))
        ok=bool(prefix_ok and stale_ok and new_ok and cfg_ok)
        rec={'trial':trial,'ok':ok,'switch_rpc_latency_ms':sw_ms,'switch_rpc_wall_s':sw_lat,
             'head_len':len(head),'rest_len':len(rest),'uart_total':len(total),'uart_is_prefix':prefix_ok,
             'extra_uart':len(extra_u),'stale_ble_bytes':len(stale_ble),'extra_up':len(up),
             'new_ble_ok':new_ok,'new_ble_len':len(got_new),'config_ok':cfg_ok,'config_resp':mask(resp),
             'pub_mid':mid,'route_before_latency_s':lat0}
        EV.add(event='F05',**rec); results.append(rec); ok_all &= ok
        print('F05B trial',trial,'ok',ok,'uart',len(total),'prefix',prefix_ok,'stale_ble',len(stale_ble),'switch_ms',sw_ms)
        # ensure route MQTT->UART for next trial happens at top loop
    # verify final config via BLE
    dp=await get_datapipe(c); st=await c.v1('device.status',{},timeout=10); up_end=st['data'].get('uptime_ms')
    EV.add(event='after_trials',datapipe=dp,uptime_end=up_end)
    await set_routes(c,2,5,2,EV,'F05B_RESTORE_ROUTES')
    await c.close(); uart.close(); pc.close()
    after=wait_snapshot_after(up_end,timeout=40)
    delta=None
    if after and base:
        delta={}
        for port in (0,1,2):
            b=base.get(port); a=after.get(port)
            if b and a:
                delta[str(port)]={k:a[k]-b[k] for k in ('rx','peak','overrun','tx','drop','busy_timeout')}
                delta[str(port)]['raw']=a
        delta['host_uart_received_sum']=sum(r['uart_total'] for r in results)
        delta['sent_downlink_m2u_bytes']=sum(4096 for r in results if 'trial' in r)
        delta['inferred_queued_stale']=delta['sent_downlink_m2u_bytes']-delta.get('0',{}).get('tx',0)-delta.get('0',{}).get('drop',0)
        delta['expected_mqtt_rx_data_bytes']=delta['sent_downlink_m2u_bytes']+len(results)*128
        delta['real_backlog_observed']=bool(delta.get('0',{}).get('tx',0) < delta['sent_downlink_m2u_bytes'])
    EV.add(event='F05_summary',results=[r['ok'] for r in results],all_ok=bool(ok_all),baseline=base,after=after,delta=delta,snapshots=after)
    print('F05B_SUMMARY',json.dumps({'all_ok':ok_all,'results':[r['ok'] for r in results],'delta':delta},ensure_ascii=False))
asyncio.run(main())
