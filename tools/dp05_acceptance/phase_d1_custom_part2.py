import asyncio, os, sys, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from r2lib import *
EV=Evidence(evidence_path('phase_d1_custom2.jsonl'), reset=True)
async def rpc_call(pc, req, timeout=6):
    mark=pc.mark(); pc.publish(CUSTOM_RPC, json.dumps(req,separators=(',',':')), qos=1)
    deadline=time.time()+timeout
    while time.time()<deadline:
        hits=[]
        for m in pc.since(mark):
            if m['topic']!=CUSTOM_RESP: continue
            try: obj=json.loads(m['payload'].decode())
            except Exception: continue
            if str(obj.get('id'))==str(req.get('id')): hits.append(obj)
        if hits:
            await asyncio.sleep(0.05)
            return hits[0], len([m for m in pc.since(mark) if m['topic']==CUSTOM_RESP])
        await asyncio.sleep(0.02)
    return None,0
async def main():
    c=await open_session()
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'), int(env('IOTHUB_CUSTOM_PORT','1883')), name='d1bpc')
    pc.connect(8); pc.subscribe(UP_TOPIC,1,5); pc.subscribe(CUSTOM_RESP,1,5)
    res={}
    await set_routes(c,4,0,1,EV,'D01b_binary_route')
    p=bytes(range(256))*2
    # down
    uart.flush_input(); c.clear_data(); mark=pc.mark(); pc.publish(DOWN_TOPIC,p,qos=1)
    got=uart.read_exact(len(p),timeout=4.0,settle=0.05)
    await asyncio.sleep(0.3); up=b''.join(x['payload'] for x in pc.since(mark) if x['topic']==UP_TOPIC); ble=c.take_data()
    ok1=(got==p and len(up)==0 and len(ble)==0)
    # up
    mark=pc.mark(); c.clear_data(); uart.flush_input(); uart.write(p)
    b,msgs=await asyncio.to_thread(pc.wait_bytes, UP_TOPIC, len(p), 4.0, mark, 0.1)
    idle_u=uart.read_for(0.05); idle_b=c.take_data()
    ok2=(b==p and len(idle_u)==0 and len(idle_b)==0)
    EV.add(event='binary_transparency',down_ok=ok1,up_ok=ok2,down_got=len(got),up_got=len(b),up_msgs=len(msgs),sent_sha256=sha256(p),down_sha256=sha256(got),up_sha256=sha256(b))
    print('binary',ok1,ok2); res['binary']=bool(ok1 and ok2)
    # separation
    await set_routes(c,0,0,1,EV,'D01b_sep_route')
    raw=b'{"id":"mix-raw","version":"1.0","cmd":"config.get","args":{}}'
    uart.flush_input(); c.clear_data(); mark=pc.mark(); pc.publish(DOWN_TOPIC,raw,qos=1)
    got=uart.read_exact(len(raw),timeout=3.0,settle=0.05)
    await asyncio.sleep(0.5)
    respmsgs=[m for m in pc.since(mark) if m['topic']==CUSTOM_RESP]
    sep1=(got==raw and len(respmsgs)==0)
    uart.flush_input(); mark2=pc.mark()
    req={'id':'d01b-sep-rpc','version':'1.0','cmd':'config.get','args':{'domains':['datapipe']}}
    resp,count=await rpc_call(pc,req,timeout=5)
    await asyncio.sleep(0.3); uextra=uart.read_for(0.3)
    sep2=bool(resp and resp.get('ok') and count==1 and len(uextra)==0)
    EV.add(event='rpc_data_separation',raw_ok=sep1,raw_got=len(got),unexpected_resp=len(respmsgs),rpc_ok=sep2,resp_count=count,uart_bytes=len(uextra))
    print('sep',sep1,sep2); res['sep']=bool(sep1 and sep2)
    # route modification via MQTT RPC
    req={'id':'d01b-route-rpc','version':'1.0','cmd':'config.set','args':{'patch':{'data_route_uart1':2,'data_route_ble':1,'data_route_mqtt':0}}}
    resp,count=await rpc_call(pc,req,timeout=5)
    dp=await get_datapipe(c)
    route_ok=bool(resp and resp.get('ok') and count==1 and dp['saved']=={'data_route_uart1':2,'data_route_ble':1,'data_route_mqtt':0} and dp['effective']==dp['saved'])
    uart.flush_input(); c.clear_data()
    p1=make_payload(128,'D01B-RPCROUTE|B2U|',seed='d01b-rb')
    await c.data_write(p1,chunk=128,response=True)
    g1=uart.read_exact(128,timeout=3.0,settle=0.05); eb=c.take_data()
    okd1=(g1==p1 and len(eb)==0)
    p2=make_payload(128,'D01B-RPCROUTE|U2B|',seed='d01b-ru')
    c.clear_data(); uart.flush_input(); uart.write(p2)
    g2=await c.wait_data(128,timeout=3.0,settle=0.05); eu=uart.read_for(0.05)
    okd2=(g2==p2 and len(eu)==0)
    EV.add(event='rpc_route_modify',response=mask(resp),response_count=count,datapipe=dp,route_ok=route_ok,b2u_ok=okd1,u2b_ok=okd2)
    print('rpc route',route_ok,okd1,okd2); res['mqtt_rpc_route']=bool(route_ok and okd1 and okd2)
    await set_routes(c,2,5,2,EV,'D01b_restore_routes')
    res['mqtt_remote_uart_config']='COVERED_BY_PHASE_C_R2'
    EV.add(event='summary',phase='D1b',results=res)
    print('SUMMARY',json.dumps(res))
    uart.close(); pc.close(); await c.close()
asyncio.run(main())
