import asyncio, sys, json, time
sys.path.insert(0, '/tmp/dp07b-20261220')
from dp07a_lib import *
EV=Evidence('/tmp/dp07b-20261220/evidence/R2b_priority_u2b.jsonl', reset=True)

def last_policy_after(size):
    txt=serial_since(size)
    lines=[l for l in txt.splitlines() if 'conn params policy:' in l or 'conn params:' in l]
    return lines[-8:]

async def connect_fresh(gen):
    c=await open_session()
    st=await c.v1('device.status',{},timeout=15); d=st.get('data') or {}
    return c, {'gen':gen,'status_ble':d.get('ble'),'status_mqtt':d.get('mqtt'),'uptime_ms':d.get('uptime_ms'),'reset_reason':d.get('reset_reason')}

async def main():
    c=await open_session(); await check_identity(c,EV)
    # ensure route UART1 -> BLE
    await set_routes_ble(c,2,0,0,'R2_U2B_route',EV)
    await asyncio.sleep(0.3)
    await c.close()
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    # Get a fresh pipe snapshot before groups (latest existing or next periodic)
    await asyncio.sleep(0.5)
    latest=latest_pipe_snapshots()
    if not latest:
        pre=await wait_pipe_after(0,timeout=45)
    else:
        pre=latest
    EV.add(event='pipe_pre',snapshots=pre,available=pre is not None)
    print('PIPE_PRE',pre,flush=True)
    all_recs=[]; groups=[]; allok=True
    for g in range(1,4):
        sz=serial_size()
        c,cinfo=await connect_fresh(g)
        await asyncio.sleep(0.5)
        policy=last_policy_after(sz)
        # wait a little for device serial connection log/policy
        await asyncio.sleep(0.2)
        policy=last_policy_after(sz)
        EV.add(event='group_connect',group=g,**cinfo,policy_lines=policy)
        print('GROUP',g,'connect mtu',((cinfo.get('status_ble') or {}).get('mtu') if isinstance(cinfo.get('status_ble'),dict) else cinfo.get('status_ble')),'policy',policy,flush=True)
        starts=[]
        recs=[]
        for r in range(10):
            p=make_payload(4096,f'R2|U2B|G{g}|R{r:02d}|',seed=f'd07ar2u2b-{g}-{r}')
            c.clear_data(); lm=c.data_log_mark(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
            t0=time.monotonic(); uw=await asyncio.to_thread(uart.write,p); tw=round(time.monotonic()-t0,3)
            got=await wait_ble(c,4096,8.0,0.25); el=round(time.monotonic()-t0,3)
            await asyncio.sleep(0.15); extra=c.take_data(); extra_u=await asyncio.to_thread(uart.read_for,0.05)
            notifs=c.data_log_since(lm)
            nlen=[x['len'] for x in notifs]; ntime=[round((x['t']-t0)*1000,1) for x in notifs]
            ok=bool(got==p and len(extra)==0 and len(extra_u)==0 and len(got)==4096)
            rec={'event':'round','group':g,'round':r,'ok':ok,'sent_len':len(p),'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),
                 'first_diff':first_diff(p,got),'uart_write_s':tw,'elapsed_s':el,'notif_count':len(notifs),'notif_total':sum(nlen),
                 'notif_lens':nlen,'notif_ms':ntime,'extra_ble':len(extra),'extra_uart':len(extra_u)}
            EV.add(**rec); recs.append(rec); all_recs.append(rec); allok &= ok
            print(f'U2B G{g} R{r} ok',ok,'len',len(got),'s',el,'notifs',len(notifs),'lens_head',nlen[:3],flush=True)
            await asyncio.sleep(0.1)
            if not ok:
                # stop on first failure; close and abort
                try: await c.close()
                except Exception: pass
                uart.close(); EV.add(event='summary',overall_ok=False,stopped_at={'group':g,'round':r},groups=groups,rounds=len(all_recs))
                print('FIRST_FAILURE STOP',g,r,flush=True)
                raise SystemExit(2)
        # group done; record and close connection for reconnect between groups
        c2,cinfo_end=await connect_fresh(0) if False else (None,None)
        groups.append({'group':g,'connect':cinfo,'rounds_ok':[x['ok'] for x in recs],'rounds':len(recs),
                       'sent_bytes':sum(x['sent_len'] for x in recs),'got_bytes':sum(x['got_len'] for x in recs),
                       'notif_count':sum(x['notif_count'] for x in recs),'max_elapsed_s':max(x['elapsed_s'] for x in recs)})
        try: await c.close()
        except Exception: pass
        await asyncio.sleep(0.6)
    # fresh pipe snapshot after all groups using uptime watermark
    tmp=await open_session(); end_dev=await status_up(tmp); await tmp.close()
    post=await wait_pipe_after(end_dev,timeout=45)
    delta=pipe_delta(pre,post) if pre and post else None
    EV.add(event='pipe_post',pre=pre,post=post,delta=delta,available=post is not None)
    req_zero={}
    if delta:
        req_zero={'uart1_overrun':delta.get('0',{}).get('overrun'),'ble_drop':delta.get('1',{}).get('drop'),'ble_busy_timeout':delta.get('1',{}).get('busy_timeout'),
                  'ble_tx':delta.get('1',{}).get('tx'),'uart1_rx':delta.get('0',{}).get('rx'),'expected_bytes':3*10*4096}
    stats_ok=bool(delta and req_zero.get('uart1_overrun')==0 and req_zero.get('ble_drop')==0 and req_zero.get('ble_busy_timeout')==0
                  and req_zero.get('ble_tx')==req_zero.get('expected_bytes') and req_zero.get('uart1_rx')==req_zero.get('expected_bytes'))
    overall=bool(allok and stats_ok)
    EV.add(event='summary',phase='R2_priority_u2b',overall_ok=overall,all_rounds_ok=allok,stats_ok=stats_ok,stats=req_zero,groups=groups,rounds=len(all_recs),pipe_pre=pre,pipe_post=post,pipe_delta=delta)
    print('SUMMARY overall',overall,'allok',allok,'stats_ok',stats_ok,'stats',req_zero,'groups',json.dumps([{k:v for k,v in g.items() if k!='connect'} for g in groups],ensure_ascii=False),flush=True)
    uart.close()
asyncio.run(main())
