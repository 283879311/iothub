import asyncio, sys, json, time, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from r2lib import *
EV=Evidence(evidence_path('phase_b_r2_v2.jsonl'), reset=True)

def bits(mask): return [n for n,b in (('uart',1),('ble',2),('mqtt',4)) if mask & b]

class Holder:
    def __init__(self, c):
        self.c = c
        self.t0 = time.time()
        self.reconnects = 0
    async def reconnect(self):
        try: await self.c.close()
        except Exception: pass
        self.c = await open_session()
        self.t0 = time.time(); self.reconnects += 1
        return self.c
    async def maybe_reconnect(self):
        if time.time() - self.t0 > 20.0:
            await self.reconnect()
        return self.c

async def recv_dest(dest, c, uart, pc, mark, n, timeout=4.0):
    if dest=='uart':
        return uart.read_exact(n, timeout=timeout, settle=0.05), []
    if dest=='ble':
        return await c.wait_data(n, timeout=timeout, settle=0.06), []
    if dest=='mqtt':
        b,msgs=pc.wait_bytes(UP_TOPIC, n, timeout=timeout, start=mark, settle=0.1)
        return b, msgs

async def send_src(src, payload, c, uart, pc):
    if src=='uart':
        uart.write(payload)
    elif src=='ble':
        await c.data_write(payload, chunk=240, response=True)
    elif src=='mqtt':
        pc.publish(DOWN_TOPIC, payload, qos=1)

async def one_case(name, route, src, expected_dests, payload, holder, uart, pc):
    c = await holder.maybe_reconnect()
    mark=pc.mark(); c.clear_data(); uart.flush_input()
    await send_src(src, payload, c, uart, pc)
    rec={'test':name,'route':list(route),'source':src,'destinations':expected_dests,'payload_len':len(payload),'sent_sha256':sha256(payload)}
    ok=True
    results={}
    for dest in ('uart','ble','mqtt'):
        if dest in expected_dests:
            got,_ = await recv_dest(dest, c, uart, pc, mark, len(payload), timeout=4.0)
            m=(got==payload)
            results[dest]={'received':len(got),'match':m,'got_sha256':sha256(got)}
            if not m: ok=False
    # let any wrong-path bytes surface (MQTT aggregation flush 250ms)
    await asyncio.sleep(0.35)
    for dest in ('uart','ble','mqtt'):
        if dest in expected_dests: continue
        if dest=='uart':
            extra=uart.read_for(0.03)
        elif dest=='ble':
            extra=c.take_data()
        else:
            ms=pc.since(mark)
            extra=b''.join(m['payload'] for m in ms if m['topic']==UP_TOPIC)
        results[dest]={'unexpected_bytes':len(extra)}
        if len(extra)!=0: ok=False
    rec['results']=results; rec['ok']=ok
    EV.add(event='round', **rec)
    return ok

async def run_direction(holder, uart, pc, name, route, src, dest, sizes_rounds, extended=False):
    c = await holder.reconnect()
    await set_routes(c,*route,EV,name)
    allok=True
    for size,rounds in sizes_rounds:
        for r in range(rounds):
            tag=f'{name}|{src}>{dest}|s{size}|r{r:02d}|'
            p=make_payload(size, tag, seed=f'{name}-{size}-{r}')
            t0=time.time()
            if extended and src=='uart' and size>2048:
                # pace large UART streams into 2048B segments so the 8-slot queue can drain
                c = await holder.maybe_reconnect()
                mark=pc.mark(); c.clear_data(); uart.flush_input()
                got=bytearray()
                for off in range(0,size,2048):
                    uart.write(p[off:off+2048]); await asyncio.sleep(0.35)
                b,_=await recv_dest('mqtt', c, uart, pc, mark, size, timeout=6.0)
                ok=(b==p)
                ev={'test':name,'src':src,'dest':dest,'size':size,'round':r,'extended':True,'segmented':True,'ok':ok,'sent_len':len(p),'sent_sha256':sha256(p),'got_len':len(b),'got_sha256':sha256(b),'elapsed_s':round(time.time()-t0,3)}
            else:
                ok=await one_case(name, route, src, [dest], p, holder, uart, pc)
                # one_case already logged a round event; skip duplicate? we log our own summary too
                ev=None
            if ev is not None:
                EV.add(event='round_ext', **ev)
            if not ok:
                print('FAIL',name,src,'->',dest,size,r); allok=False; break
        if allok: print('PASS',name,src,'->',dest,size,rounds,'rounds')
        else: break
    return allok

async def matrix_case(name, route, holder, uart, pc):
    c = await holder.reconnect()
    ok=await set_routes(c,*route,EV,name)
    for src,mask,idx in (('uart',route[0],0),('ble',route[1],1),('mqtt',route[2],2)):
        p=make_payload(64, f'{name}|{src}|', seed=f'{name}-{src}')
        good=await one_case(name, route, src, bits(mask), p, holder, uart, pc)
        if not good:
            print('FAIL matrix',name,src); ok=False
    print('MATRIX',name,'PASS' if ok else 'FAIL')
    return ok

async def mqtt_rpc_call(pc, req, timeout=5):
    mark=pc.mark()
    pc.publish(CUSTOM_RPC, json.dumps(req,separators=(',',':')), qos=1)
    deadline=time.time()+timeout
    matches=[]
    while time.time()<deadline:
        for m in pc.since(mark):
            if m['topic']!=CUSTOM_RESP: continue
            try: obj=json.loads(m['payload'].decode())
            except Exception: continue
            if str(obj.get('id'))==str(req.get('id')):
                matches.append(obj)
        if matches:
            time.sleep(0.05)
            extra=[m for m in pc.since(mark) if m['topic']==CUSTOM_RESP]
            return matches[0], len(extra)
        time.sleep(0.02)
    return None, 0

async def main():
    c=await open_session()
    holder=Holder(c)
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'), int(env('IOTHUB_CUSTOM_PORT','1883')), name='bpc')
    pc.connect(8)
    pc.subscribe(UP_TOPIC,1,5)
    pc.subscribe(CUSTOM_RESP,1,5)
    res={}
    # B02 six directions 20/256/600 x10
    res['UART->BLE']=await run_direction(holder,uart,pc,'B02-U2B',(2,0,0),'uart','ble',[(20,10),(256,10),(600,10)])
    res['BLE->UART']=await run_direction(holder,uart,pc,'B02-B2U',(0,1,0),'ble','uart',[(20,10),(256,10),(600,10)])
    res['UART->MQTT']=await run_direction(holder,uart,pc,'B02-U2M',(4,0,0),'uart','mqtt',[(20,10),(256,10),(600,10)])
    res['MQTT->UART']=await run_direction(holder,uart,pc,'B02-M2U',(0,0,1),'mqtt','uart',[(20,10),(256,10),(600,10)])
    res['BLE->MQTT']=await run_direction(holder,uart,pc,'B02-B2M',(0,4,0),'ble','mqtt',[(20,10),(256,10),(600,10)])
    res['MQTT->BLE']=await run_direction(holder,uart,pc,'B02-M2B',(0,0,2),'mqtt','ble',[(20,10),(256,10),(600,10)])
    # B02 extended 1024/2048/4096 for four MQTT directions (3 rounds 1024, 2 rounds 2048/4096)
    ext=[(1024,3),(2048,2),(4096,2)]
    res['UART->MQTT ext']=await run_direction(holder,uart,pc,'B02E-U2M',(4,0,0),'uart','mqtt',ext,extended=True)
    res['MQTT->UART ext']=await run_direction(holder,uart,pc,'B02E-M2U',(0,0,1),'mqtt','uart',ext)
    res['BLE->MQTT ext']=await run_direction(holder,uart,pc,'B02E-B2M',(0,4,0),'ble','mqtt',ext)
    res['MQTT->BLE ext']=await run_direction(holder,uart,pc,'B02E-M2B',(0,0,2),'mqtt','ble',ext)
    # B01 matrix remaining multi-route cases
    for name,route in [('B01-7',(2,1,0)),('B01-8',(4,0,1)),('B01-9',(0,4,2)),('B01-10',(6,0,0)),('B01-11',(6,5,3)),('B01-12',(0,0,0))]:
        res[name]=await matrix_case(name,route,holder,uart,pc)
    # MQTT RPC route change test: set routes from all-off to BLE->UART via iothub/rpc, verify config.get & data path
    c = await holder.reconnect()
    req={'id':'r2-route-rpc-1','version':'1.0','cmd':'config.set','args':{'patch':{'data_route_uart1':0,'data_route_ble':1,'data_route_mqtt':0}}}
    resp,count=await mqtt_rpc_call(pc,req,timeout=5)
    dp=await get_datapipe(c)
    rpc_ok=bool(resp and resp.get('ok') and count==1 and dp['saved']=={'data_route_uart1':0,'data_route_ble':1,'data_route_mqtt':0} and dp['effective']==dp['saved'])
    EV.add(event='mqtt_rpc_route',request=req,response=resp,response_count=count,datapipe=dp,ok=rpc_ok)
    print('MQTT RPC route set:', 'PASS' if rpc_ok else 'FAIL', 'responses', count)
    # data path works after MQTT RPC route change
    p=make_payload(64,'RPCROUTE|BLE->UART|',seed='rpcroute')
    dp_ok=await one_case('B01-RPC-ROUTE',(0,1,0),'ble',['uart'],p,holder,uart,pc)
    EV.add(event='mqtt_rpc_route_data',ok=dp_ok)
    res['B01-MQTT-RPC-route']=bool(rpc_ok and dp_ok)
    # restore original saved routes
    c = await holder.maybe_reconnect()
    await set_routes(c,2,5,2,EV,'B_restore_original')
    res['ble_reconnects']=holder.reconnects
    EV.add(event='summary',phase='B_r2',results=res)
    print('SUMMARY',json.dumps(res))
    uart.close(); pc.close(); await c.close()

asyncio.run(main())
