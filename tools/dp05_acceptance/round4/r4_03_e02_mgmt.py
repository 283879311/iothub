import asyncio,sys,json,time
sys.path.insert(0,'/tmp/dp06a-r4')
from r3lib import *
EV=Evidence('/tmp/dp06a-r4/evidence/r4_03_e02_mgmt.jsonl',reset=True)
EXPECT='a86e6ce8f'
async def main():
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    c=await open_session(); await c.login()
    await set_routes(c,2,0,0,EV,'R4_E02_U2B_route')
    st=await c.v1('device.status',{},timeout=10); up0=(st.get('data') or {}).get('uptime_ms')
    res=[]; allok=True
    try:
        for tr in range(3):
            payload=make_payload(8192,f'R4E02|U2B|T{tr}|',seed=f'r4e02-{tr}')
            c.clear_data(); await asyncio.to_thread(uart.flush_input)
            t0=time.time()
            burst=asyncio.create_task(asyncio.to_thread(uart.write,payload))
            cmds=[]
            idx=0
            while not burst.done():
                started_during=not burst.done()
                tc=time.time()
                try:
                    resp=await c.v1('device.info',{},timeout=6)
                    lat=round((time.time()-tc)*1000,1)
                    ok=bool(resp.get('ok') and (resp.get('data') or {}).get('build_sha')==EXPECT)
                    cmds.append({'idx':idx,'started_during_burst':started_during,'end_during_burst':not burst.done(),
                                 'write_status':'ok','latency_ms':lat,'ok':ok,'response':resp})
                except Exception as e:
                    lat=round((time.time()-tc)*1000,1)
                    cmds.append({'idx':idx,'started_during_burst':started_during,'end_during_burst':not burst.done(),
                                 'write_status':'error','latency_ms':lat,'ok':False,'error':f'{type(e).__name__}: {e}'})
                idx+=1
                await asyncio.sleep(0.02)
            await burst; burst_s=round(time.time()-t0,3)
            # after-burst management commands
            for j in range(3):
                tc=time.time()
                try:
                    resp=await c.v1('device.info',{},timeout=6); lat=round((time.time()-tc)*1000,1)
                    ok=bool(resp.get('ok') and (resp.get('data') or {}).get('build_sha')==EXPECT)
                    cmds.append({'idx':idx,'started_during_burst':False,'end_during_burst':False,'write_status':'ok','latency_ms':lat,'ok':ok,'response':resp})
                except Exception as e:
                    cmds.append({'idx':idx,'started_during_burst':False,'end_during_burst':False,'write_status':'error','latency_ms':round((time.time()-tc)*1000,1),'ok':False,'error':f'{type(e).__name__}: {e}'})
                idx+=1
            # wait BLE stream settle
            end=time.time()+3.0; last=time.time(); last_len=len(c.data_buf)
            while time.time()<end:
                cur=len(c.data_buf)
                if cur!=last_len: last_len=cur; last=time.time()
                elif time.time()-last>0.35: break
                await asyncio.sleep(0.02)
            await asyncio.sleep(0.2)
            old=c.take_data()
            old_prefix=(len(old)<=len(payload) and payload.startswith(old))
            # recovery marker via UART->BLE
            recp=make_payload(256,f'R4E02|RECOVERY|T{tr}|',seed=f'r4e02rec-{tr}')
            c.clear_data(); await asyncio.to_thread(uart.flush_input)
            await asyncio.to_thread(uart.write,recp)
            dl=time.time()+3.0
            while time.time()<dl and len(c.data_buf)<256: await asyncio.sleep(0.002)
            await asyncio.sleep(0.2); got_rec=c.take_data()
            during=[x for x in cmds if x['started_during_burst']]
            after=[x for x in cmds if not x['started_during_burst']]
            ok=bool(len(during)>=1 and all(x['ok'] for x in cmds) and got_rec==recp and len(got_rec)==256 and len(old)<=len(payload))
            rec={'scenario':'E02_U2B_8192_MGMT','trial':tr,'ok':ok,'burst_s':burst_s,'sent_bytes':len(payload),'received_bytes':len(old),
                 'difference_bytes':len(payload)-len(old),'received_is_prefix':old_prefix,'received_sha256':sha256(old),
                 'cmds_during':len(during),'cmds_after':len(after),'cmds':cmds,
                 'recovery_ok':got_rec==recp,'recovery_len':len(got_rec),'old_after_drain':len(old)-len(old)}
            EV.add(event='e02',**rec); res.append(rec); allok &= ok
            print('E02',tr,'ok',ok,'burst',burst_s,'recv',len(old),'during_cmds',len(during),'after_cmds',len(after),'allcmd_ok',all(x['ok'] for x in cmds),'rec',got_rec==recp,'lat',[x['latency_ms'] for x in cmds])
            if not ok: break
        st=await c.v1('device.status',{},timeout=10); up1=(st.get('data') or {}).get('uptime_ms')
        await set_routes(c,2,5,2,EV,'R4_E02_restore_routes')
        EV.add(event='summary',scenario='E02_U2B_8192_MGMT',results=[r['ok'] for r in res],ok=bool(allok and len(res)==3),uptime_start=up0,uptime_end=up1)
        print('SUMMARY',json.dumps({'ok':bool(allok and len(res)==3),'trials':[r['ok'] for r in res],'during_cmds':[r['cmds_during'] for r in res],'lat':[[x['latency_ms'] for x in r['cmds']] for r in res]}))
    finally:
        uart.close(); await c.close()
asyncio.run(main())
