import asyncio,sys,json,time
sys.path.insert(0,'/tmp/dp05-r3')
from r3lib import *
EV=Evidence('/tmp/dp05-r3/evidence/r3_04c_f06.jsonl',reset=True)
SER='/tmp/dp05-r3/evidence/serial_round3.log'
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
    await set_routes(c,0,0,2,EV,'F06_MQTT_TO_BLE')
    pa=MqttPc(env('IOTHUB_CUSTOM_HOST'),int(env('IOTHUB_CUSTOM_PORT')),name='r3f06'); pa.connect(8)
    pa.subscribe(UP_TOPIC,1,5)
    text=open(SER,encoding='utf-8',errors='ignore').read(); base=latest_pipe_snapshots(text)
    EV.add(event='baseline_snapshot',snapshots=base)
    p=make_payload(4096,'F06R3|PARTIAL|',seed='f06r3')
    c.clear_data(); t0=time.time()
    mid=pa.publish(DOWN_TOPIC,p,qos=1,timeout=5)
    # wait for first DATA notification
    dl=time.time()+2.0
    while time.time()<dl and len(c.data_buf)==0:
        await asyncio.sleep(0.001)
    first_seen=len(c.data_buf)
    first_notifs=[len(x) for x in c.data_notifications]
    partial_bytes=bytes(c.data_buf)
    t_disc=time.time()-t0
    try: await c.close()
    except Exception: pass
    EV.add(event='disconnect',first_seen=first_seen,first_notifs=first_notifs,partial_len=len(partial_bytes),
           partial_is_prefix=p.startswith(partial_bytes) if len(partial_bytes)<=len(p) else False,
           disconnect_at_s=round(t_disc,4),pub_mid=mid)
    await asyncio.sleep(1.2)
    # reconnect and verify no stale continuation / new route intact
    c2=await open_session(); await c2.login()
    await asyncio.sleep(0.8)
    stale_after_reconnect=c2.take_data()
    p2=make_payload(128,'F06R3|NEW|',seed='f06r3new')
    pa.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
    got_new=await c2.wait_data(128,timeout=3.0,settle=0.15)
    await asyncio.sleep(0.5)
    tail=c2.take_data()
    new_ok=(got_new==p2 and len(tail)==0)
    st=await c2.v1('device.status',{},timeout=10); up_end=st['data'].get('uptime_ms')
    dp=await get_datapipe(c2)
    rec={'event':'F06_result','partial_len':len(partial_bytes),'partial_is_prefix':p.startswith(partial_bytes) if len(partial_bytes)<=len(p) else False,
         'stale_after_reconnect':len(stale_after_reconnect),'new_marker_ok':new_ok,'new_marker_len':len(got_new),
         'tail_after_new':len(tail),'old_sent_len':len(p),'datapipe':dp,'uptime_end':up_end}
    EV.add(**rec)
    print('F06 host',json.dumps({k:v for k,v in rec.items() if k not in ('datapipe',)}))
    await set_routes(c2,2,5,2,EV,'F06_RESTORE_ROUTES')
    await c2.close(); pa.close()
    after=wait_snapshot_after(up_end,timeout=40)
    delta=None
    if after and base:
        delta={}
        for port in (0,1,2):
            b=base.get(port); a=after.get(port)
            if b and a:
                delta[str(port)]={k:a[k]-b[k] for k in ('rx','peak','overrun','tx','drop','busy_timeout')}
                delta[str(port)]['raw']=a
        delta['expected_mqtt_rx_data']=len(p)+len(p2)
        delta['ble_tx_plus_drop']=delta.get('1',{}).get('tx',0)+delta.get('1',{}).get('drop',0)
        delta['expected_ble_dispatched']=len(p)+len(p2)
    snap_rec={'event':'F06_summary','baseline':base,'after':after,'delta':delta,'snapshots':after,
              'host_partial_len':len(partial_bytes),'host_new_ok':new_ok}
    EV.add(**snap_rec)
    print('F06_SUMMARY',json.dumps({'delta':delta,'host_partial_len':len(partial_bytes),'new_ok':new_ok},ensure_ascii=False))
asyncio.run(main())
