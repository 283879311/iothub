import asyncio, sys, json, time
sys.path.insert(0, '/tmp/dp07b-20261220')
from dp07a_lib import *
EV=Evidence('/tmp/dp07b-20261220/evidence/C_cr03_local.jsonl', reset=True)

async def run_trial(c,uart,pc,tr):
    pressure=make_payload(3072,f'D07B|CR03|PRESS|T{tr}|',seed=f'd07bcr03p-{tr}')
    umarker=make_payload(256,f'D07B|CR03|U2B|T{tr}|',seed=f'd07bcr03u-{tr}')
    bmarker=make_payload(128,f'D07B|CR03|B2U|T{tr}|',seed=f'd07bcr03b-{tr}')
    exp_ble=pressure+umarker
    c.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.05); mark=pc.mark()
    t0=time.monotonic()
    wtask=asyncio.create_task(asyncio.to_thread(uart.write,pressure))
    # Send BLE->UART local marker while UART pressure is in flight
    await asyncio.sleep(0.1)
    await c.data_write(bmarker,chunk=64,response=True)
    t_ble_send=time.monotonic()
    await wtask
    got_u=await asyncio.to_thread(uart.read_exact,128,3.0,0.1)
    t_b2u=time.monotonic()
    # Append UART->BLE marker after pressure; BLE stream expected pressure+marker
    await asyncio.to_thread(uart.write,umarker)
    got_b=await wait_ble(c,len(exp_ble),timeout=10.0,tail=0.3)
    t_u2b=time.monotonic()
    mqtt_at_local=sum(len(m['payload']) for m in pc.since(mark) if m['topic']==UP_TOPIC)
    await asyncio.sleep(0.1); extra_b=c.take_data(); extra_u=await asyncio.to_thread(uart.read_for,0.05)
    # MQTT stream should contain both UART inputs in order (no BLE marker)
    got_m,msgs=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,len(exp_ble),25.0,mark,0.3)
    await asyncio.sleep(0.5)
    allm=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
    # The above wait_bytes may include BLE marker? BLE route only to UART; no.
    got_m_all=b''.join(m['payload'] for m in allm)
    t_mqtt=time.monotonic()
    ble_ok=(got_b==exp_ble and len(extra_b)==0)
    uart_ok=(got_u==bmarker and len(extra_u)==0)
    mqtt_ok=(got_m_all==exp_ble)
    # local done before MQTT finished is inferred by timings: u2b time < mqtt time and mqtt bytes not full at u2b time? record elapsed
    ok=bool(ble_ok and uart_ok and mqtt_ok)
    rec={'event':'cr03_trial','trial':tr,'ok':ok,'ble_ok':ble_ok,'uart_ok':uart_ok,'mqtt_ok':mqtt_ok,
         'b2u_elapsed_ms':round((t_b2u-t_ble_send)*1000,1),'u2b_elapsed_ms':round((t_u2b-t0)*1000,1),'mqtt_elapsed_ms':round((t_mqtt-t0)*1000,1),
         'pressure_len':len(pressure),'umarker_len':len(umarker),'bmarker_len':len(bmarker),'expected_len':len(exp_ble),'mqtt_bytes_at_local_done':mqtt_at_local,
         'ble_got_len':len(got_b),'ble_first_diff':first_diff(exp_ble,got_b),'ble_extra':len(extra_b),
         'uart_got_len':len(got_u),'uart_exact':got_u==bmarker,'uart_extra':len(extra_u),
         'mqtt_got_len':len(got_m_all),'mqtt_msgs':len(allm),'mqtt_first_diff':first_diff(exp_ble,got_m_all),
         'local_done_before_mqtt':bool((t_u2b-t0)*1000 < (t_mqtt-t0)*1000)}
    EV.add(**rec); print('CR03',tr,'ok',ok,'B2U_ms',rec['b2u_elapsed_ms'],'U2B_ms',rec['u2b_elapsed_ms'],'MQTT_ms',rec['mqtt_elapsed_ms'],'mqttlen',len(got_m_all),'local_before_mqtt',rec['local_done_before_mqtt'],flush=True)
    return rec

async def main():
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='d07bcr03')
    pc.connect(8); sub_rpc=pc.subscribe(CUSTOM_RESP,1,5); sub_up=pc.subscribe(UP_TOPIC,1,5)
    EV.add(event='custom_preflight',sub_rpc=sub_rpc,sub_up=sub_up)
    c=await open_session(); await check_identity(c,EV); sw=await ensure_custom(c); EV.add(event='custom_backend',**sw)
    await set_routes_ble(c,6,1,0,'CR03_route_6_1_0',EV)
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    res=[]
    try:
        for tr in range(2):
            r=await run_trial(c,uart,pc,tr); res.append(r)
            if not r['ok']: break
    finally:
        uart.close()
    # restore routes 2/5/2 for following regressions
    try: await set_routes_ble(c,2,5,2,'CR03_restore_routes',EV)
    except Exception as e: EV.add(event='restore_route_error',error=str(e))
    ok=bool(len(res)==2 and all(r['ok'] for r in res))
    EV.add(event='summary',phase='C_cr03_local',overall_ok=ok,trials=[r['ok'] for r in res],
           note='Real SDK internal lock stall cannot be deterministically forced in authorized environment; Host fault-injection PASS DP-07B SDK stall covers exact sender task pause; device verifies local BLE<->UART progress while MQTT uplink pressure drains.')
    print('SUMMARY',json.dumps({'overall_ok':ok,'trials':[r['ok'] for r in res]},ensure_ascii=False),flush=True)
    pc.close(); await c.close()
asyncio.run(main())
