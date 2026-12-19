import asyncio, os, sys, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from r2lib import *
EV=Evidence(evidence_path('demo_dns_test.jsonl'), reset=True)
class H:
    def __init__(self,c): self.c=c; self.t0=time.time()
    async def maybe(self):
        if time.time()-self.t0>20:
            try: await self.c.close()
            except Exception: pass
            self.c=await open_session(); self.t0=time.time()
        return self.c
async def wait_backend(h, backend, host, port, timeout=18):
    dl=time.time()+timeout; last=None
    while time.time()<dl:
        c=await h.maybe()
        st=await c.v1('device.status',{},timeout=10)
        cf=await c.v1('config.get',{'domains':['mqtt']},timeout=10)
        mq=(cf.get('data') or {}).get('mqtt') or {}; md=(st.get('data') or {}).get('mqtt') or {}
        last=(mq,md)
        if mq.get('mqtt_backend')==backend and mq.get('mqtt_host')==host and mq.get('mqtt_port')==port and md.get('connected'):
            return True,last
        await asyncio.sleep(0.4)
    return False,last
async def main():
    h=H(await open_session())
    c=await h.maybe()
    demo_host=env('IOTHUB_DEMO_HOST','demo.thingsboard.io'); demo_port=int(env('IOTHUB_DEMO_PORT','1883')); demo_tok=env('IOTHUB_DEMO_TOKEN')
    patch={'mqtt_backend':'tb_cloud','mqtt_host':demo_host,'mqtt_port':demo_port,'mqtt_use_tls':False,'mqtt_token':demo_tok}
    r=await c.v1('config.set',{'patch':patch},timeout=20)
    ok,last=await wait_backend(h,'tb_cloud',demo_host,demo_port,timeout=18)
    EV.add(event='demo_connect',request_host=demo_host,request_port=demo_port,response=mask(r),ok=ok,config_mask=mask((last[0] if last else {})),status_mqtt=(last[1] if last else {}))
    print('demo connected',ok,'last_mqtt',last[1] if last else None)
    # restore original TB config
    c=await h.maybe()
    orig={'mqtt_backend':'tb_selfhost','mqtt_host':env('IOTHUB_TB_HOST'),'mqtt_port':int(env('IOTHUB_TB_PORT')),'mqtt_use_tls':False,'mqtt_token':env('IOTHUB_TB_TOKEN')}
    r2=await c.v1('config.set',{'patch':orig},timeout=20)
    ok2,last2=await wait_backend(h,'tb_selfhost',env('IOTHUB_TB_HOST'),int(env('IOTHUB_TB_PORT')),timeout=20)
    EV.add(event='restore_tb',ok=ok2,response=mask(r2),config_mask=mask((last2[0] if last2 else {})))
    print('restored TB',ok2)
    # restore routes just in case
    c=await h.maybe(); await set_routes(c,2,5,2,EV,'demo_restore_routes')
    EV.add(event='summary',demo_connected=ok,restored_tb=ok2)
    await c.close()
asyncio.run(main())
