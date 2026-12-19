import asyncio, os, sys, json, time, base64
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from r2lib import *
EV=Evidence(evidence_path('f08_retest.jsonl'), reset=True)
class H:
    def __init__(self,c): self.c=c; self.t0=time.time()
    async def maybe(self):
        if time.time()-self.t0>20:
            try: await self.c.close()
            except Exception: pass
            self.c=await open_session(); self.t0=time.time()
        return self.c
async def wait_conn(h, backend, port, timeout=20):
    dl=time.time()+timeout; last=None
    while time.time()<dl:
        c=await h.maybe()
        st=await c.v1('device.status',{},timeout=10)
        cf=await c.v1('config.get',{'domains':['mqtt']},timeout=10)
        mq=(cf.get('data') or {}).get('mqtt') or {}; md=(st.get('data') or {}).get('mqtt') or {}
        last=(mq,md)
        if mq.get('mqtt_backend')==backend and mq.get('mqtt_port')==port and md.get('connected'):
            return True,last
        await asyncio.sleep(0.4)
    return False,last
def set_custom(c):
    return c.v1('config.set',{'patch':{'mqtt_backend':'custom','mqtt_host':env('IOTHUB_CUSTOM_HOST'),'mqtt_port':int(env('IOTHUB_CUSTOM_PORT')),'mqtt_use_tls':False,'token_clear':True}},timeout=20)
def set_tb(c):
    return c.v1('config.set',{'patch':{'mqtt_backend':'tb_selfhost','mqtt_host':env('IOTHUB_TB_HOST'),'mqtt_port':int(env('IOTHUB_TB_PORT')),'mqtt_use_tls':False,'mqtt_token':env('IOTHUB_TB_TOKEN')}},timeout=20)
def set_shared(payload):
    return tb_request('POST', f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/attributes/SHARED_SCOPE", body={'data':base64.b64encode(payload).decode()})
async def main():
    h=H(await open_session()); uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    c=await h.maybe(); await set_routes(c,0,0,1,EV,'F08_route')
    r0=await set_custom(c); okc,_=await wait_conn(h,'custom',int(env('IOTHUB_CUSTOM_PORT')),15)
    EV.add(event='switch_custom',ok=okc,response=mask(r0))
    hist=make_payload(64,'F08|HISTORICAL|',seed='f08hist')
    sh,_=set_shared(hist); EV.add(event='set_hist',status=sh)
    c=await h.maybe(); r1=await set_tb(c); okt,_=await wait_conn(h,'tb_selfhost',int(env('IOTHUB_TB_PORT')),20)
    uart.flush_input(); await asyncio.sleep(4.0)
    hb=await asyncio.to_thread(uart.read_for,0.2)
    EV.add(event='hist_ignored',ok=bool(okt and len(hb)==0),bytes=len(hb),tb_connected=okt)
    live=make_payload(128,'F08|LIVE-AFTER-RECONNECT|',seed='f08live')
    sl,_=set_shared(live)
    got=await asyncio.to_thread(uart.read_exact,128,5.0,0.05)
    ex=uart.read_for(0.1)
    live_ok=bool(sl==200 and got==live and len(ex)==0)
    EV.add(event='live_forwarded',ok=live_ok,api_status=sl,got_len=len(got),sent_sha256=sha256(live),got_sha256=sha256(got),extra=len(ex))
    # also verify route still MQTT->UART and config
    # cleanup
    st_d,_=tb_request('DELETE', f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/SHARED_SCOPE?keys=data")
    c=await h.maybe(); await set_routes(c,2,5,2,EV,'F08_restore_routes')
    st=await c.v1('device.status',{},timeout=10); cf=await c.v1('config.get',{'domains':['mqtt']},timeout=10)
    EV.add(event='summary',hist_ok=(len(hb)==0 and okt),live_ok=live_ok,cleanup=st_d,mqtt=mask(cf['data'].get('mqtt')),
           mqtt_connected=(st['data'].get('mqtt') or {}).get('connected'),ok=bool(len(hb)==0 and okt and live_ok))
    print(json.dumps({'hist_ignored':bool(okt and len(hb)==0),'live_ok':live_ok,'got_len':len(got),'summary_ok':bool(len(hb)==0 and okt and live_ok),'cleanup':st_d},ensure_ascii=False))
    uart.close(); await c.close()
asyncio.run(main())
