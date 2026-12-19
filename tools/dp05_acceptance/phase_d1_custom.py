import asyncio, sys, json, time, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from r2lib import *
EV=Evidence(evidence_path('phase_d1_custom.jsonl'), reset=True)

class Holder:
    def __init__(self,c): self.c=c; self.t0=time.time(); self.reconnects=0
    async def reconnect(self):
        try: await self.c.close()
        except Exception: pass
        self.c=await open_session(); self.t0=time.time(); self.reconnects+=1; return self.c
    async def maybe(self):
        if time.time()-self.t0>20: await self.reconnect()
        return self.c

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
    return None, 0

async def main():
    holder=Holder(await open_session())
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'), int(env('IOTHUB_CUSTOM_PORT','1883')), name='d1pc')
    pc.connect(8); pc.subscribe(UP_TOPIC,1,5); pc.subscribe(CUSTOM_RESP,1,5)
    res={}
    # D01 preflight re-check clean
    m=pc.mark(); t=f"dp05/preflight/{int(time.time()*1000)}"; sub=pc.subscribe(t,1,5)
    probe=b'D01-PREFLIGHT'; pc.publish(t,probe,1); gotm=pc.wait_for(lambda x: x['topic']==t and x['payload']==probe,3)
    res['broker_preflight']=bool(gotm)
    EV.add(event='broker_preflight',ok=bool(gotm),suback=sub,topic=t)
    # 1) MQTT downlink sizes to UART
    c=await holder.reconnect(); await set_routes(c,0,0,1,EV,'D01_down')
    down_ok=True
    for size in (600,1024,2048,4096):
        for r in range(2):
            p=make_payload(size,f'D01M2U|{size}|{r}|',seed=f'd01down-{size}-{r}')
            uart.flush_input(); c.clear_data(); mark=pc.mark()
            pc.publish(DOWN_TOPIC,p,qos=1)
            got=uart.read_exact(size,timeout=4.0,settle=0.05)
            await asyncio.sleep(0.3)
            up=b''.join(x['payload'] for x in pc.since(mark) if x['topic']==UP_TOPIC)
            ble_extra=c.take_data()
            good=(got==p and len(up)==0 and len(ble_extra)==0)
            EV.add(event='down_size',size=size,round=r,ok=good,sent_len=len(p),got_len=len(got),sent_sha256=sha256(p),got_sha256=sha256(got),unexpected_up=len(up),unexpected_ble=len(ble_extra))
            if not good: down_ok=False; print('FAIL down',size,r,len(got),len(up),len(ble_extra))
        print('D01 down',size,'ok' if down_ok else 'FAIL')
    res['downlink_sizes']=down_ok
    # 2) MQTT uplink aggregation integrity
    c=await holder.maybe(); await set_routes(c,4,0,0,EV,'D01_up')
    up_ok=True
    for size in (20,256,600,1024,2048,4096):
        for r in range(2):
            p=make_payload(size,f'D01U2M|{size}|{r}|',seed=f'd01up-{size}-{r}')
            mark=pc.mark(); c.clear_data(); uart.flush_input()
            if size>2048:
                for off in range(0,size,2048):
                    uart.write(p[off:off+2048]); await asyncio.sleep(0.35)
            else:
                uart.write(p)
            b,msgs=pc.wait_bytes(UP_TOPIC,size,timeout=5.0,start=mark,settle=0.1)
            extra_uart=uart.read_for(0.05); extra_ble=c.take_data()
            good=(b==p and len(extra_uart)==0 and len(extra_ble)==0)
            EV.add(event='up_size',size=size,round=r,ok=good,sent_len=len(p),got_len=len(b),sent_sha256=sha256(p),got_sha256=sha256(b),up_msgs=len(msgs),msg_lens=[len(x['payload']) for x in msgs],extra_uart=len(extra_uart),extra_ble=len(extra_ble))
            if not good: up_ok=False; print('FAIL up',size,r,len(b))
        print('D01 up',size,'ok' if up_ok else 'FAIL')
    res['uplink_agg']=up_ok
    # 3) binary zero/FF/CRLF transparency
    await set_routes(c,4,0,1,EV,'D01_binary')
    pat=bytes(range(256))*2
    p=pat
    # MQTT -> UART
    uart.flush_input(); c.clear_data(); mark=pc.mark()
    pc.publish(DOWN_TOPIC,p,qos=1)
    got=uart.read_exact(len(p),timeout=4.0,settle=0.05)
    await asyncio.sleep(0.3); up=b''.join(x['payload'] for x in pc.since(mark) if x['topic']==UP_TOPIC)
    ok_b1=(got==p and len(up)==0 and len(c.take_data())==0)
    # UART -> MQTT
    mark=pc.mark(); c.clear_data(); uart.flush_input(); uart.write(p)
    b,msgs=pc.wait_bytes(UP_TOPIC,len(p),timeout=5.0,start=mark,settle=0.1)
    extra_u=uart.read_for(0.05); extra_b=c.take_data()
    ok_b2=(b==p and len(extra_u)==0 and len(extra_b)==0)
    EV.add(event='binary_transparency',down_ok=ok_b1,up_ok=ok_b2,len=len(p),down_sha256=sha256(got),up_sha256=sha256(b),up_msgs=len(msgs))
    res['binary']=bool(ok_b1 and ok_b2); print('binary',res['binary'])
    # 4) RPC vs raw data separation
    c=await holder.maybe(); await set_routes(c,0,0,1,EV,'D01_separation')
    raw=b'{"id":"mix-raw","version":"1.0","cmd":"config.get","args":{}}'
    uart.flush_input(); c.clear_data(); mark=pc.mark()
    pc.publish(DOWN_TOPIC,raw,qos=1)
    got=uart.read_exact(len(raw),timeout=3.0,settle=0.05)
    await asyncio.sleep(0.5)
    resp_msgs=[m for m in pc.since(mark) if m['topic']==CUSTOM_RESP]
    sep1=(got==raw and len(resp_msgs)==0)
    # RPC request to config.get (read-only)
    uart.flush_input(); mark2=pc.mark()
    req={'id':'d01-sep-rpc-1','version':'1.0','cmd':'config.get','args':{'domains':['datapipe']}}
    resp,count=await rpc_call(pc,req,timeout=5)
    await asyncio.sleep(0.3)
    uextra=uart.read_for(0.3)
    sep2=bool(resp and resp.get('ok') and count==1 and len(uextra)==0)
    EV.add(event='rpc_data_separation',raw_data_ok=sep1,raw_uart_len=len(got),raw_unexpected_resp=len(resp_msgs),rpc_ok=sep2,rpc_resp_count=count,rpc_uart_bytes=len(uextra))
    res['rpc_data_sep']=bool(sep1 and sep2); print('sep',res['rpc_data_sep'])
    # 5) MQTT RPC route modification
    req={'id':'d01-route-rpc-1','version':'1.0','cmd':'config.set','args':{'patch':{'data_route_uart1':2,'data_route_ble':1,'data_route_mqtt':0}}}
    resp,count=await rpc_call(pc,req,timeout=5)
    dp=await get_datapipe(c)
    route_ok=bool(resp and resp.get('ok') and count==1 and dp['saved']=={'data_route_uart1':2,'data_route_ble':1,'data_route_mqtt':0} and dp['effective']==dp['saved'])
    EV.add(event='rpc_route_modify',response=mask(resp),response_count=count,datapipe=dp,ok=route_ok)
    # data works on new route (BLE->UART and UART->BLE)
    uart.flush_input(); c.clear_data()
    p=make_payload(128,'D01-RPCROUTE|B2U|',seed='d01routeb')
    await c.data_write(p,chunk=128,response=True)
    g=uart.read_exact(128,timeout=3.0,settle=0.05); extra_b=c.take_data()
    okd1=(g==p and len(extra_b)==0)
    p2=make_payload(128,'D01-RPCROUTE|U2B|',seed='d01routeu')
    c.clear_data(); uart.flush_input(); uart.write(p2)
    g2=await c.wait_data(128,timeout=3.0,settle=0.05); extra_u=uart.read_for(0.05)
    okd2=(g2==p2 and len(extra_u)==0)
    EV.add(event='rpc_route_data',b2u_ok=okd1,u2b_ok=okd2)
    res['mqtt_rpc_route']=bool(route_ok and okd1 and okd2); print('rpc route',res['mqtt_rpc_route'])
    res['mqtt_remote_uart_config']='COVERED_BY_PHASE_C_R2'
    # restore routes original
    c=await holder.maybe(); await set_routes(c,2,5,2,EV,'D01_restore_routes')
    res['ble_reconnects']=holder.reconnects
    EV.add(event='summary',phase='D1_custom',results=res)
    print('SUMMARY',json.dumps(res))
    uart.close(); pc.close(); await c.close()

asyncio.run(main())
