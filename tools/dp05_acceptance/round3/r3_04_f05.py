import asyncio,sys,json,time
sys.path.insert(0,'/tmp/dp05-r3')
from r3lib import *
EV=Evidence('/tmp/dp05-r3/evidence/r3_04_f05.jsonl',reset=True)
SER='/tmp/dp05-r3/evidence/serial_round3.log'

async def fast_config_set(c, patch, timeout=4.0):
    c.seq += 1; rid=f'fast-{c.seq}'
    req={'id':rid,'version':'1.0','cmd':'config.set','args':{'patch':patch}}
    if c.token: req['token']=c.token
    payload=(json.dumps(req,separators=(',',':'))+'\n').encode()
    for i in range(0,len(payload),200):
        await c.cli.write_gatt_char(CMD_RX, payload[i:i+200], response=True)
    dl=time.time()+timeout
    while time.time()<dl:
        if rid in c.pending: return c.pending.pop(rid)
        await asyncio.sleep(0.005)
    raise TimeoutError('fast config.set timeout')

def drain_uart(uart, duration=1.5, idle=0.3):
    end=time.time()+duration; last=time.time(); out=bytearray()
    while time.time()<end:
        b=uart.read_for(0.02)
        if b: out.extend(b); last=time.time()
        elif time.time()-last>idle: break
    return bytes(out)

def wait_snapshot_after(ref_dev_ms, timeout=40.0):
    dl=time.time()+timeout
    while time.time()<dl:
        try: text=open(SER,encoding='utf-8',errors='ignore').read()
        except Exception: text=''
        snaps={p:{} for p in (0,1,2)}
        for s in parse_pipe_lines(text):
            snaps[s['port']]=s
        if all(snaps[p] for p in (0,1,2)) and min(snaps[p]['dev_ms'] for p in (0,1,2))>ref_dev_ms:
            return snaps
        time.sleep(0.5)
    return None

async def main():
    c=await open_session(); await c.login()
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'),int(env('IOTHUB_CUSTOM_PORT')),name='r3f05'); pc.connect(8)
    pc.subscribe(UP_TOPIC,1,5); pc.subscribe(CUSTOM_RESP,1,5)
    # baseline snapshot (latest in serial log; ensure after previous traffic settled)
    text=open(SER,encoding='utf-8',errors='ignore').read()
    base=latest_pipe_snapshots(text)
    EV.add(event='baseline_snapshot',snapshots=base)
    results=[]; ok_all=True
    for trial in range(3):
        await fast_config_set(c,{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':1})
        await asyncio.sleep(0.15)
        p=make_payload(4096,f'F05R3|STALE|T{trial}|',seed=f'f05r3-{trial}')
        uart.flush_input(); c.clear_data(); mark=pc.mark()
        mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
        head=uart.read_exact(256,timeout=1.0,settle=0.01)
        t_sw=time.time()
        resp=await fast_config_set(c,{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':2})
        sw_ms=round((time.time()-t_sw)*1000,1)
        rest=drain_uart(uart,duration=1.5,idle=0.25)
        total=head+rest
        await asyncio.sleep(0.3)
        stale_ble=c.take_data()
        extra_u=uart.read_for(0.1)
        up=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
        prefix_ok=(len(total)<=len(p) and p.startswith(total) and len(extra_u)==0)
        stale_ok=(len(stale_ble)==0)
        # new route works MQTT->BLE
        p2=make_payload(128,f'F05R3|NEW|T{trial}|',seed=f'f05r3new-{trial}')
        pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
        got_new=await c.wait_data(128,timeout=3.0,settle=0.05)
        new_ok=(got_new==p2)
        # check config
        cfgr=await c.v1('config.get',{'domains':['datapipe']},timeout=10)
        dp=(cfgr.get('data') or {}).get('datapipe') or {}
        cfg_ok=(resp.get('ok') and dp.get('saved')=={'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':2}
                and dp.get('effective')==dp.get('saved'))
        ok=bool(prefix_ok and stale_ok and new_ok and cfg_ok and len(head)==256)
        rec={'trial':trial,'ok':ok,'switch_latency_ms':sw_ms,'head_len':len(head),'rest_len':len(rest),
             'uart_total':len(total),'uart_is_prefix':prefix_ok,'extra_uart':len(extra_u),
             'stale_ble_bytes':len(stale_ble),'extra_up':len(up),
             'new_ble_ok':new_ok,'new_ble_len':len(got_new),'config_ok':bool(cfg_ok),
             'pub_mid':mid,'datapipe':dp}
        EV.add(event='F05',**rec); results.append(rec); ok_all &= ok
        print('F05 trial',trial,'ok',ok,'uart',len(total),'prefix',prefix_ok,'stale_ble',len(stale_ble),'switch_ms',sw_ms)
        # restore route MQTT->UART for next trial (also drains)
        await fast_config_set(c,{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':1})
        await asyncio.sleep(0.15); uart.read_for(0.1)
    st=await c.v1('device.status',{},timeout=10); uptime_end=st['data'].get('uptime_ms')
    await set_routes(c,2,5,2,EV,'F05_RESTORE_ROUTES')
    await c.close(); uart.close(); pc.close()
    after=wait_snapshot_after(uptime_end, timeout=40)
    delta=None
    if after and base:
        delta={}
        for port in (0,1,2):
            b=base.get(port); a=after.get(port)
            if b and a:
                delta[str(port)]={k:a[k]-b[k] for k in ('rx','peak','overrun','tx','drop','busy_timeout')}
                delta[str(port)]['raw']=a
        total_m2u=3*len(p)  # all same size 4096
        delta['inferred_queued_stale_or_unprinted']=total_m2u - delta.get('0',{}).get('tx',0) - delta.get('0',{}).get('drop',0)
        delta['expected_mqtt_rx']=3*4096 + 3*128
        delta['host_uart_received_sum']=sum(r['uart_total'] for r in results)
    rec={'event':'F05_summary','results':[r['ok'] for r in results],'all_ok':bool(ok_all),'uptime_end':uptime_end,
         'baseline':base,'after':after,'delta':delta}
    EV.add(**rec)
    print('F05_SUMMARY',json.dumps({'all_ok':ok_all,'trials':[r['ok'] for r in results],'delta':delta},ensure_ascii=False))
asyncio.run(main())
