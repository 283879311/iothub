import asyncio, sys, json, time, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from r2lib import *
EV=Evidence(evidence_path('phase_g_observation.jsonl'), reset=True)
DURATION=int(os.environ.get('DP05_OBSERVE_SECONDS','600'))
TB_INTERVAL=15
BLE_INTERVAL=60

def latest_tb():
    base=f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}"
    st,data=tb_request('GET', base+'/values/timeseries', timeout=8)
    if st!=200 or not isinstance(data,dict):
        return st, 0, None
    best=(0,None)
    for k,vals in data.items():
        if isinstance(vals,list) and vals:
            for v in vals:
                ts=int(v.get('ts',0) or 0)
                if ts>best[0]: best=(ts,k)
    return st, best[0], best[1]

async def ble_sample(i):
    try:
        c=await open_session()
        st=await c.v1('device.status',{},timeout=10)
        await c.close()
        d=st.get('data',{})
        return {'ok':True,'uptime_ms':d.get('uptime_ms'),'reset_reason':d.get('reset_reason'),
                'heap':d.get('heap'),'mqtt':d.get('mqtt'),
                'network':{k:d.get('network',{}).get(k) for k in ('sta_connected','sta_has_ip','mqtt_connected','cfg_state')}}
    except Exception as e:
        return {'ok':False,'error':f'{type(e).__name__}: {e}'}

async def main():
    start=time.time()
    next_tb=start; next_ble=start
    idx=0; samples=[]; ble_samples=[]
    while True:
        now=time.time()
        elapsed=now-start
        if elapsed>=DURATION: break
        if now>=next_tb:
            try:
                st,ts,key=latest_tb()
                rec={'event':'tb_poll','elapsed_s':round(elapsed,1),'status':st,'latest_ts_ms':ts,'key':key,'ts_age_s':round((time.time()*1000-ts)/1000,1) if ts else None}
            except Exception as e:
                rec={'event':'tb_poll','elapsed_s':round(elapsed,1),'status':None,'error':f'{type(e).__name__}: {e}'}
            EV.add(**rec); samples.append(rec)
            next_tb += TB_INTERVAL
        if now>=next_ble:
            rec=await ble_sample(idx)
            rec['event']='ble_sample'; rec['elapsed_s']=round((time.time()-start),1)
            # remove verbose nested if None
            EV.add(**rec); ble_samples.append(rec)
            idx+=1
            next_ble = time.time() + BLE_INTERVAL
        # sleep to next event but at most 2s chunks
        now=time.time()
        nxt=min(next_tb,next_ble,start+DURATION)
        delay=max(0.1,min(2.0,nxt-now))
        await asyncio.sleep(delay)
    # analyze
    tb_ok=all(s.get('status')==200 for s in samples if 'status' in s)
    ts_list=[s['latest_ts_ms'] for s in samples if s.get('status')==200 and s.get('latest_ts_ms')]
    ts_monotonic=all(b>=a for a,b in zip(ts_list,ts_list[1:])) if ts_list else False
    unique_ts=sorted(set(ts_list))
    max_gap_ms=0
    for a,b in zip(unique_ts,unique_ts[1:]):
        max_gap_ms=max(max_gap_ms,b-a)
    # account sampling interval: telemetry every 10s; max gap between observed unique ts should be <= TB_INTERVAL+15s ~30s
    ts_ok=bool(ts_list and ts_list[-1]-ts_list[0] >= (DURATION-120)*1000 and max_gap_ms <= 35000)
    ble_ok=all(s.get('ok') for s in ble_samples)
    uptimes=[s['uptime_ms'] for s in ble_samples if s.get('ok') and s.get('uptime_ms') is not None]
    uptime_mono=all(b>a for a,b in zip(uptimes,uptimes[1:])) if len(uptimes)>=2 else False
    resets=set(s.get('reset_reason') for s in ble_samples if s.get('ok'))
    mqtt_ok=all((s.get('mqtt') or {}).get('connected') is True for s in ble_samples if s.get('ok'))
    net_ok=all((s.get('network') or {}).get('sta_connected') is True and (s.get('network') or {}).get('sta_has_ip') is True for s in ble_samples if s.get('ok'))
    summary={'event':'observation_summary','duration_s':DURATION,'tb_polls':len(samples),'tb_all_200':tb_ok,'tb_latest_first_ms':ts_list[0] if ts_list else None,
             'tb_latest_last_ms':ts_list[-1] if ts_list else None,'tb_ts_monotonic':ts_monotonic,'tb_max_gap_ms':max_gap_ms,'tb_continuous_ok':ts_ok,
             'ble_samples':len(ble_samples),'ble_all_ok':ble_ok,'ble_uptime_monotonic':uptime_mono,'reset_reasons':sorted(str(x) for x in resets),
             'mqtt_connected_all':mqtt_ok,'network_connected_all':net_ok,
             'ok':bool(tb_ok and ts_monotonic and ts_ok and ble_ok and uptime_mono and len(resets)==1 and mqtt_ok and net_ok)}
    EV.add(**summary)
    print(json.dumps(summary,ensure_ascii=False,indent=1))

asyncio.run(main())
