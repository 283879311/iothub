import asyncio, sys, json, time, os
sys.path.insert(0,'/tmp/dp06a-r4')
from r3lib import *
EV=Evidence('/tmp/dp06a-r4/evidence/r4_01_switch.jsonl', reset=True)
async def main():
    res={}
    host=env('IOTHUB_CUSTOM_HOST'); port=int(env('IOTHUB_CUSTOM_PORT','1883'))
    # preflight custom broker connect/sub/pub echo
    pc=MqttPc(host,port,name='r3preflight'); pc.connect(8)
    t=f"dp05/r3/preflight/{int(time.time()*1000)}"; sub=pc.subscribe(t,1,5)
    probe=b'R3-PREFLIGHT'; pc.publish(t,probe,1)
    got=pc.wait_for(lambda m: m['topic']==t and m['payload']==probe,3)
    res['broker_preflight']=bool(got); EV.add(event='broker_preflight',ok=bool(got),suback=sub)
    # minimal public topic watch
    pc.subscribe('iothub/+/data/up',1,5); await asyncio.sleep(1)
    res['observed_other_up_topics']=sorted({m['topic'] for m in pc.since(0) if m['topic']!=t})
    pc.close()
    c=await open_session()
    pre=await c.v1('config.get',{'domains':['mqtt']},timeout=15)
    r=await c.v1('config.set',{'patch':{'mqtt_backend':'custom','mqtt_host':host,'mqtt_port':port,'mqtt_use_tls':False,'token_clear':True}},timeout=20)
    ok=False; last=None
    t0=time.time()
    while time.time()-t0<15:
        st=await c.v1('device.status',{},timeout=10)
        cf=await c.v1('config.get',{'domains':['mqtt']},timeout=10)
        mq=(cf.get('data') or {}).get('mqtt') or {}; md=(st.get('data') or {}).get('mqtt') or {}
        last=(mq,md)
        if mq.get('mqtt_backend')=='custom' and mq.get('mqtt_port')==port and md.get('connected'):
            ok=True; break
        await asyncio.sleep(0.4)
    EV.add(event='switch_custom',pre=mask(pre),response=mask(r),ok=ok,config_mask=mask(last[0] if last else {}),status_mqtt=(last[1] if last else {}))
    res['switch_custom']=ok
    print(json.dumps({'preflight':res['broker_preflight'],'switch_custom':ok,'other_up_topics':res['observed_other_up_topics']},ensure_ascii=False))
    await c.close()
asyncio.run(main())
