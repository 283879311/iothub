import asyncio, sys, json, time, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from r2lib import *
EV=Evidence(evidence_path('phase_e2_r2.jsonl'), reset=True)

async def snap(c):
    t0=time.time(); st=await c.v1('device.status',{},timeout=12)
    d=st.get('data',{})
    return {'latency_ms':round((time.time()-t0)*1000,1),'heap':d.get('heap'),'uptime_ms':d.get('uptime_ms'),
            'reset_reason':d.get('reset_reason'),'mqtt':{k:(d.get('mqtt') or {}).get(k) for k in ('connected','outbox')}}

def drain_uart(uart, duration=4.0, idle=0.35):
    end=time.time()+duration; last=time.time(); out=bytearray()
    while time.time()<end:
        b=uart.read_for(0.02)
        if b:
            out.extend(b); last=time.time()
        elif time.time()-last>idle:
            break
    return bytes(out)

async def run_ble_pressure(c, uart):
    await set_routes(c,0,1,0,EV,'E02-BLE-route')
    uart.configure(115200,8,'none',1); uart.flush_input(); c.clear_data()
    before=await snap(c)
    chunks=[make_payload(200,f'E02-BLE|C{i:02d}|',seed=f'e02ble-{i}') for i in range(40)]
    t0=time.time(); write_err=None; sent_chunks=0
    try:
        for ch in chunks:
            await c.cli.write_gatt_char('6e400002-b5a3-f393-e0a9-e50e24dcca9e', ch, response=False)
            sent_chunks+=1
    except Exception as e:
        write_err=f'{type(e).__name__}: {e}'
    send_elapsed=time.time()-t0
    sent_bytes=sent_chunks*200
    during=await snap(c)
    got=drain_uart(uart, duration=5.0, idle=0.4)
    # verify received is ordered stream (allow dropped whole 200B chunks? just compare bytes count & first bytes)
    # recovery
    p_rec=make_payload(256,'E02-BLE|RECOVERY|',seed='e02ble-rec')
    uart.flush_input(); c.clear_data()
    await c.data_write(p_rec, chunk=240, response=True)
    got_rec=uart.read_exact(256,timeout=3.0,settle=0.05)
    after=await snap(c)
    rec={'channel':'ble','route':[0,1,0],'sent_chunks':sent_chunks,'sent_bytes':sent_bytes,'send_elapsed_s':round(send_elapsed,3),
         'send_rate_Bps':round(sent_bytes/max(send_elapsed,0.001),1),'write_error':write_err,
         'received_bytes':len(got),'difference_bytes':sent_bytes-len(got),
         'received_head_sha256':sha256(got[:200]) if got else None,
         'recovery_ok':got_rec==p_rec,'recovery_got':len(got_rec),
         'queue_peak_drop':'NOT_COVERED (v1 API has no data_pipe stats)',
         'heap_before':before.get('heap'),'heap_during':during.get('heap'),'heap_after':after.get('heap'),
         'admin_cmd_during_ms':during.get('latency_ms'),'uptime_before':before.get('uptime_ms'),'uptime_after':after.get('uptime_ms'),
         'no_reboot':bool(before.get('uptime_ms') is not None and after.get('uptime_ms',0)>before.get('uptime_ms',0)),
         'mqtt_connected_after':(after.get('mqtt') or {}).get('connected')}
    EV.add(event='E02',**rec); print('E02 BLE',rec['sent_bytes'],'->',rec['received_bytes'],'rec',rec['recovery_ok'],'err',write_err,'admin',rec['admin_cmd_during_ms'])
    return rec

async def run_uart_pressure(c, uart):
    await set_routes(c,2,0,0,EV,'E02-UART-route')
    c.clear_data(); uart.flush_input(); before=await snap(c)
    payload=make_payload(8192,'E02-UART|BURST|',seed='e02uart')
    t0=time.time()
    send_task=asyncio.create_task(asyncio.to_thread(uart.write, payload))
    # management command while UART burst is active
    during=await snap(c)
    await send_task
    send_elapsed=time.time()-t0
    # wait for BLE notification stream to drain
    end=time.time()+5.0; last=time.time(); last_len=0
    while time.time()<end:
        cur=len(c.data_buf)
        if cur!=last_len: last_len=cur; last=time.time()
        elif time.time()-last>0.4: break
        await asyncio.sleep(0.02)
    got=c.take_data()
    rec_ok=False
    p_rec=make_payload(256,'E02-UART|RECOVERY|',seed='e02uart-rec')
    c.clear_data(); uart.flush_input(); uart.write(p_rec)
    got_rec=await c.wait_data(256,timeout=3.0,settle=0.05)
    after=await snap(c)
    rec={'channel':'uart','route':[2,0,0],'sent_bytes':len(payload),'send_elapsed_s':round(send_elapsed,3),
         'send_rate_Bps':round(len(payload)/max(send_elapsed,0.001),1),'received_bytes':len(got),'difference_bytes':len(payload)-len(got),
         'received_head_sha256':sha256(got[:256]) if got else None,
         'recovery_ok':got_rec==p_rec,'recovery_got':len(got_rec),
         'queue_peak_drop':'NOT_COVERED (v1 API has no data_pipe stats)',
         'heap_before':before.get('heap'),'heap_during':during.get('heap'),'heap_after':after.get('heap'),
         'admin_cmd_during_ms':during.get('latency_ms'),'uptime_before':before.get('uptime_ms'),'uptime_after':after.get('uptime_ms'),
         'no_reboot':bool(before.get('uptime_ms') is not None and after.get('uptime_ms',0)>before.get('uptime_ms',0)),
         'mqtt_connected_after':(after.get('mqtt') or {}).get('connected')}
    EV.add(event='E02',**rec); print('E02 UART',rec['sent_bytes'],'->',rec['received_bytes'],'rec',rec['recovery_ok'],'admin',rec['admin_cmd_during_ms'])
    return rec

async def run_mqtt_pressure(c, uart, pc):
    await set_routes(c,0,0,1,EV,'E02-MQTT-route')
    uart.configure(115200,8,'none',1); uart.flush_input(); before=await snap(c)
    msgs=[make_payload(1024,f'E02-MQTT|M{i:02d}|',seed=f'e02mq-{i}') for i in range(20)]
    t0=time.time(); infos=[]
    for m in msgs:
        info=pc.client.publish(DOWN_TOPIC,m,qos=1,retain=False)
        if info.rc!=0: print('pub rc',info.rc)
        infos.append(info)
    # wait a bit for broker delivery while measuring admin command
    during=await snap(c)
    for info in infos:
        try: info.wait_for_publish(timeout=3)
        except Exception: pass
    await asyncio.sleep(0.5)
    send_elapsed=time.time()-t0
    got=drain_uart(uart,duration=5.0,idle=0.4)
    # recovery
    p_rec=make_payload(256,'E02-MQTT|RECOVERY|',seed='e02mq-rec')
    uart.flush_input(); pc.publish(DOWN_TOPIC,p_rec,qos=1)
    got_rec=uart.read_exact(256,timeout=3.0,settle=0.05)
    after=await snap(c)
    sent=sum(len(m) for m in msgs)
    rec={'channel':'mqtt','route':[0,0,1],'sent_bytes':sent,'send_elapsed_s':round(send_elapsed,3),
         'send_rate_Bps':round(sent/max(send_elapsed,0.001),1),'received_bytes':len(got),'difference_bytes':sent-len(got),
         'received_head_sha256':sha256(got[:256]) if got else None,
         'recovery_ok':got_rec==p_rec,'recovery_got':len(got_rec),
         'queue_peak_drop':'NOT_COVERED (v1 API has no data_pipe stats)',
         'heap_before':before.get('heap'),'heap_during':during.get('heap'),'heap_after':after.get('heap'),
         'admin_cmd_during_ms':during.get('latency_ms'),'uptime_before':before.get('uptime_ms'),'uptime_after':after.get('uptime_ms'),
         'no_reboot':bool(before.get('uptime_ms') is not None and after.get('uptime_ms',0)>before.get('uptime_ms',0)),
         'mqtt_connected_after':(after.get('mqtt') or {}).get('connected')}
    EV.add(event='E02',**rec); print('E02 MQTT',rec['sent_bytes'],'->',rec['received_bytes'],'rec',rec['recovery_ok'],'admin',rec['admin_cmd_during_ms'])
    return rec

async def main():
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'), int(env('IOTHUB_CUSTOM_PORT','1883')), name='e2pc')
    pc.connect(8); pc.subscribe(UP_TOPIC,1,5)
    results=[]
    # BLE pressure
    c=await open_session(); uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    results.append(await run_ble_pressure(c,uart)); await c.close()
    # UART pressure
    c=await open_session(); results.append(await run_uart_pressure(c,uart)); await c.close()
    # MQTT pressure
    c=await open_session(); results.append(await run_mqtt_pressure(c,uart,pc))
    # restore routes
    await set_routes(c,2,5,2,EV,'E02-restore-routes'); await c.close()
    EV.add(event='summary',phase='E02',results=results)
    print('SUMMARY',json.dumps([{k:r[k] for k in ('channel','sent_bytes','received_bytes','difference_bytes','recovery_ok','admin_cmd_during_ms','no_reboot')} for r in results]))
    uart.close(); pc.close()

asyncio.run(main())
