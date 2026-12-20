import asyncio,sys,json,time
sys.path.insert(0,'/tmp/dp06b-r5')
from r3lib import *
EV=Evidence('/tmp/dp06b-r5/evidence/r5_param_probe.jsonl',reset=True)
async def main():
    label=sys.argv[1] if len(sys.argv)>1 else 'probe'
    t0=time.monotonic()
    try:
        c=await open_session()
        r=await c.v1('device.info',{},timeout=10,token=False)
        st=await c.v1('device.status',{},timeout=10)
        rec={'event':'param_probe','label':label,'ok':bool(r.get('ok')),'info':mask(r),
             'uptime_ms':(st.get('data') or {}).get('uptime_ms'),'ble':(st.get('data') or {}).get('ble'),
             'mqtt':(st.get('data') or {}).get('mqtt'),'elapsed_s':round(time.monotonic()-t0,3)}
        EV.add(**rec); print(json.dumps(rec,ensure_ascii=False))
        await c.close()
    except Exception as e:
        rec={'event':'param_probe','label':label,'ok':False,'error':f'{type(e).__name__}: {e}','elapsed_s':round(time.monotonic()-t0,3)}
        EV.add(**rec); print(json.dumps(rec,ensure_ascii=False))
asyncio.run(main())
