import asyncio, sys, json, time, os
sys.path.insert(0, '/tmp/dp07a-r2-20261220/tools/dp05_acceptance')
from r2lib import *
EV=Evidence('/tmp/dp07a-r2-20261220/evidence/E4_concurrency.jsonl', reset=True)

class Holder:
    def __init__(self,c): self.c=c; self.t0=time.time(); self.reconnects=0
    async def reconnect(self):
        try: await self.c.close()
        except Exception: pass
        self.c=await open_session(); self.t0=time.time(); self.reconnects+=1; return self.c
    async def maybe(self):
        if time.time()-self.t0>20.0: await self.reconnect()
        return self.c

async def wait_up(pc, mark, n, timeout=4.0):
    return await asyncio.to_thread(pc.wait_bytes, UP_TOPIC, n, timeout, mark, 0.1)

async def run_ring(holder, uart, pc, name, route, rounds=50):
    c=await holder.reconnect()
    await set_routes(c,*route,EV,name)
    total_sent=0; total_got=0; failures=0; admin=[]
    ring_st=time.time()
    for r in range(rounds):
        c=await holder.maybe()
        p_u=make_payload(600,f'{name}|U|R{r:03d}|',seed=f'{name}-u-{r}')
        p_b=make_payload(600,f'{name}|B|R{r:03d}|',seed=f'{name}-b-{r}')
        p_m=make_payload(600,f'{name}|M|R{r:03d}|',seed=f'{name}-m-{r}')
        if name.startswith('E01A'):
            exp={'ble':p_u,'mqtt':p_b,'uart':p_m}
        else:
            exp={'mqtt':p_u,'uart':p_b,'ble':p_m}
        c.clear_data(); uart.flush_input(); mark=pc.mark()
        t0=time.time()
        try:
            uart.write(p_u)
            tb=asyncio.create_task(c.data_write(p_b, chunk=240, response=True))
            tm=asyncio.create_task(asyncio.to_thread(pc.publish, DOWN_TOPIC, p_m, 1))
            await asyncio.gather(tb,tm)
            gb_t=asyncio.create_task(c.wait_data(600,timeout=4.0,settle=0.05))
            gu_t=asyncio.create_task(asyncio.to_thread(uart.read_exact,600,4.0,0.05))
            gm_t=asyncio.create_task(wait_up(pc,mark,600,4.0))
            gb,gu,gm=await asyncio.gather(gb_t,gu_t,gm_t)
            gm=gm[0]
        except Exception as e:
            gb=b''; gu=b''; gm=b''
            EV.add(event='round',ring=name,round=r,ok=False,error=f'{type(e).__name__}: {e}',elapsed_s=round(time.time()-t0,3))
            print('FAIL EXC',name,r,e); failures+=1; break
        ok=(gb==exp['ble'] and gu==exp['uart'] and gm==exp['mqtt'] and len(gb)==600 and len(gu)==600 and len(gm)==600)
        rec={'event':'round','ring':name,'route':list(route),'round':r,'ok':ok,'elapsed_s':round(time.time()-t0,3),
             'sent':{'uart':sha256(p_u),'ble':sha256(p_b),'mqtt':sha256(p_m)},
             'got':{'ble':{'len':len(gb),'sha256':sha256(gb)},'uart':{'len':len(gu),'sha256':sha256(gu)},'mqtt':{'len':len(gm),'sha256':sha256(gm)}},
             'matches':{'ble':gb==exp['ble'],'uart':gu==exp['uart'],'mqtt':gm==exp['mqtt']}}
        EV.add(**rec)
        total_sent += 1800; total_got += len(gb)+len(gu)+len(gm)
        if not ok:
            failures+=1; print('FAIL',name,r,rec['matches'],len(gb),len(gu),len(gm)); break
        # interleaved read-only management command
        if (r+1) % 5 == 0:
            t1=time.time()
            try:
                sr=await c.v1('device.info',{},timeout=5)
                dt=round((time.time()-t1)*1000,1)
                ok_cmd=bool(sr.get('ok') and (sr.get('data') or {}).get('build_sha')=='d6e3ffbab' and (sr.get('data') or {}).get('device_id')=='IotHub-C8E4')
            except Exception as e:
                dt=round((time.time()-t1)*1000,1); ok_cmd=False; sr={'error':str(e)}
            admin.append({'after_round':r,'latency_ms':dt,'ok':ok_cmd})
            EV.add(event='admin_cmd',ring=name,after_round=r,latency_ms=dt,ok=ok_cmd)
            if not ok_cmd: print('ADMIN FAIL',name,r)
            if not ok_cmd: failures+=1; break
    # route still active?
    c=await holder.maybe()
    dp=await get_datapipe(c)
    route_ok=(dp['saved']=={'data_route_uart1':route[0],'data_route_ble':route[1],'data_route_mqtt':route[2]} and dp['effective']==dp['saved'])
    elapsed=round(time.time()-ring_st,2)
    res={'ring':name,'route':list(route),'rounds_requested':rounds,'rounds_sent':sum(1 for _ in []) if False else None,'total_sent_bytes':total_sent,'total_got_bytes':total_got,'failures':failures,'route_still_active':route_ok,'elapsed_s':elapsed,'admin_cmds':len(admin),'admin_all_ok':all(x['ok'] for x in admin),'admin_max_latency_ms':max([x['latency_ms'] for x in admin],default=0)}
    # count rounds recorded from EV? pass directly
    res['rounds_completed']=rounds if failures==0 else None
    EV.add(event='ring_summary',**res)
    print('RING',name,'sent',total_sent,'got',total_got,'fail',failures,'elapsed',elapsed,'admin',len(admin),'ok',all(x['ok'] for x in admin))
    return res, failures

async def main():
    holder=Holder(await open_session())
    _i=await holder.c.v1('device.info',{},timeout=10)
    print('CONCURRENCY_IDENTITY',(_i.get('data') or {}).get('device_id'),(_i.get('data') or {}).get('build_sha'))
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'), int(env('IOTHUB_CUSTOM_PORT','1883')), name='epc')
    pc.connect(8); pc.subscribe(UP_TOPIC,1,5)
    res={}
    a,fa=await run_ring(holder,uart,pc,'E01A_UART-BLE-MQTT',(2,4,1),50)
    b,fb=await run_ring(holder,uart,pc,'E01B_UART-MQTT-BLE',(4,1,2),50)
    c=await holder.maybe(); await set_routes(c,2,5,2,EV,'E_restore_routes')
    res={'E01A':a,'E01B':b,'failures':fa+fb,'ble_reconnects':holder.reconnects}
    EV.add(event='summary',phase='E01',results=res)
    print('SUMMARY',json.dumps(res)[:800])
    uart.close(); pc.close(); await c.close()

asyncio.run(main())
