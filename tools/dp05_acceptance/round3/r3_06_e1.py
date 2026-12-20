import asyncio,sys,json,time,os
sys.path.insert(0,'/tmp/dp05-r3')
from r3lib import *
EV=Evidence('/tmp/dp05-r3/evidence/r3_06_e1.jsonl',reset=True)
SER='/tmp/dp05-r3/evidence/serial_round3.log'
EXPECT_SHA='350f3752c'
ROUNDS=100

class Holder:
    def __init__(self,c): self.c=c; self.t0=time.time(); self.reconnects=0
    async def reconnect(self):
        try: await self.c.close()
        except Exception: pass
        self.c=await open_session(); self.t0=time.time(); self.reconnects+=1; return self.c
    async def maybe(self):
        if time.time()-self.t0>18.0: await self.reconnect()
        return self.c

async def wait_up(pc,mark,n,timeout=4.0):
    return await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,n,timeout,mark,0.1)

async def run_ring(holder,uart,pc,name,route,rounds):
    c=await holder.reconnect()
    await set_routes(c,*route,EV,name+'_routes')
    st0=await c.v1('device.status',{},timeout=10)
    up_start=st0['data'].get('uptime_ms'); reset0=st0['data'].get('reset_reason')
    ring_st=time.time(); failures=0; admin=[]; admin_max=0; completed=0
    mqtt_target_bytes=0; mqtt_target_msgs=0; dup_msgs=0; up_mids=[]
    down_publish_mids=[]; down_ack_count=0
    for r in range(rounds):
        c=await holder.maybe()
        p_u=make_payload(600,f'{name}|U|R{r:03d}|',seed=f'{name}-u-{r}')
        p_b=make_payload(600,f'{name}|B|R{r:03d}|',seed=f'{name}-b-{r}')
        p_m=make_payload(600,f'{name}|M|R{r:03d}|',seed=f'{name}-m-{r}')
        if name.startswith('E01A'):
            exp={'ble':p_u,'mqtt':p_b,'uart':p_m}
        else:
            exp={'mqtt':p_u,'uart':p_b,'ble':p_m}
        c.clear_data(); uart.flush_input(); mark=pc.mark(); ack_mark=len(pc.publish_acks)
        t0=time.time()
        try:
            write_u=asyncio.create_task(asyncio.to_thread(uart.write,p_u))
            write_b=asyncio.create_task(c.data_write(p_b,chunk=240,response=True))
            write_m=asyncio.create_task(asyncio.to_thread(pc.publish,DOWN_TOPIC,p_m,1,False,5))
            await asyncio.gather(write_u,write_b,write_m)
            down_mid=write_m.result()
            # locate downlink PUBACK in publish_acks (publish waits for it)
            down_ack=None
            with pc.lock:
                for a in pc.publish_acks[ack_mark:]:
                    if a.get('mid')==down_mid: down_ack=a
            gb_t=asyncio.create_task(c.wait_data(600,timeout=4.0,settle=0.08))
            gu_t=asyncio.create_task(asyncio.to_thread(uart.read_exact,600,4.0,0.05))
            gm_t=asyncio.create_task(wait_up(pc,mark,600,4.0))
            gb,gu,gm=await asyncio.gather(gb_t,gu_t,gm_t)
            gm_msgs=list(gm[1]); gm_bytes=gm[0]
            # tail window
            await asyncio.sleep(0.12)
            extra_msgs=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
            extra_up=b''.join(m['payload'] for m in extra_msgs)
            extra_b=c.take_data(); extra_u=uart.read_for(0.02)
        except Exception as e:
            rec={'event':'round','ring':name,'route':list(route),'round':r,'ok':False,'error':f'{type(e).__name__}: {e}','elapsed_s':round(time.time()-t0,3)}
            EV.add(**rec); print('FAIL EXC',name,r,e); failures+=1; break
        got_up_by_topic=[m for m in extra_msgs]
        up_all=b''.join(m['payload'] for m in got_up_by_topic)
        ok=(gb==exp['ble'] and gu==exp['uart'] and up_all==exp['mqtt'] and len(gb)==600 and len(gu)==600 and len(up_all)==600
            and len(extra_b)==0 and len(extra_u)==0)
        up_meta=[{'t':round(m['t']-t0,4),'len':len(m['payload']),'sha256':sha256(m['payload'])[:16],'mid':m.get('mid'),'dup':bool(m.get('dup')),'qos':m.get('qos'),'retain':bool(m.get('retain'))} for m in got_up_by_topic]
        # actual mqtt target is whichever src feeds mqtt
        if name.startswith('E01A'):
            # mqtt up comes from BLE p_b; target downstream is UART p_m
            pass
        mqtt_target_bytes += len(up_all); mqtt_target_msgs += len(got_up_by_topic)
        for m in got_up_by_topic:
            if m.get('dup'): dup_msgs += 1
            up_mids.append(m.get('mid'))
        down_publish_mids.append(down_mid)
        if down_ack and down_ack.get('rc')==0: down_ack_count += 1
        rec={'event':'round','ring':name,'route':list(route),'round':r,'ok':ok,'elapsed_s':round(time.time()-t0,3),
             'sent':{'uart':{'len':len(p_u),'sha256':sha256(p_u)},'ble':{'len':len(p_b),'sha256':sha256(p_b)},'mqtt':{'len':len(p_m),'sha256':sha256(p_m)}},
             'got':{'ble':{'len':len(gb),'sha256':sha256(gb)},'uart':{'len':len(gu),'sha256':sha256(gu)},'mqtt':{'len':len(up_all),'sha256':sha256(up_all),'msg_count':len(got_up_by_topic)}},
             'matches':{'ble':gb==exp['ble'],'uart':gu==exp['uart'],'mqtt':up_all==exp['mqtt']},
             'tail':{'ble':len(extra_b),'uart':len(extra_u),'mqtt_bytes':len(up_all)-600},
             'down_pub':{'mid':down_mid,'ack_rc':down_ack.get('rc') if down_ack else None,'ack_time':down_ack.get('t') if down_ack else None},
             'up_msgs':up_meta}
        EV.add(**rec)
        completed += 1
        if not ok:
            failures+=1; print('FAIL',name,r,rec['matches'],len(gb),len(gu),len(up_all),rec['tail']); break
        if (r+1)%5==0:
            t1=time.time()
            try:
                sr=await c.v1('device.info',{},timeout=5)
                dt=round((time.time()-t1)*1000,1)
                ok_cmd=bool(sr.get('ok') and (sr.get('data') or {}).get('build_sha')==EXPECT_SHA)
            except Exception as e:
                dt=round((time.time()-t1)*1000,1); ok_cmd=False; sr={'error':str(e)}
            admin.append({'after_round':r,'latency_ms':dt,'ok':ok_cmd})
            admin_max=max(admin_max,dt)
            EV.add(event='admin_cmd',ring=name,after_round=r,latency_ms=dt,ok=ok_cmd)
            if not ok_cmd: print('ADMIN FAIL',name,r,sr); failures+=1; break
    # end-of-ring stable window: no stray data on any path for 1.2 s
    end_mark=pc.mark()
    c=await holder.maybe()
    await asyncio.sleep(1.2)
    tail_b=c.take_data(); tail_u=uart.read_for(0.05)
    stray_up=[m for m in pc.since(end_mark) if m['topic']==UP_TOPIC]
    await asyncio.sleep(0.5)
    stray_up2=[m for m in pc.since(end_mark) if m['topic']==UP_TOPIC]
    stray_bytes=b''.join(m['payload'] for m in stray_up2)
    st1=await c.v1('device.status',{},timeout=10)
    up_end=st1['data'].get('uptime_ms'); reset1=st1['data'].get('reset_reason')
    dp=await get_datapipe(c)
    route_ok=(dp['saved']=={'data_route_uart1':route[0],'data_route_ble':route[1],'data_route_mqtt':route[2]} and dp['effective']==dp['saved'])
    elapsed=round(time.time()-ring_st,2)
    summary={'event':'ring_summary','ring':name,'route':list(route),'rounds_requested':rounds,'rounds_completed':completed,
             'failures':failures,'total_expected_bytes':rounds*1800,'mqtt_target_bytes':mqtt_target_bytes,'mqtt_target_msgs':mqtt_target_msgs,
             'expected_mqtt_target_bytes':rounds*600,'mqtt_dup_msgs':dup_msgs,'down_publish_acks_ok':down_ack_count,
             'stray_ble':len(tail_b),'stray_uart':len(tail_u),'stray_mqtt':len(stray_bytes),
             'route_still_active':route_ok,'elapsed_s':elapsed,'admin_cmds':len(admin),'admin_all_ok':all(x['ok'] for x in admin),'admin_max_latency_ms':admin_max,
             'uptime_start':up_start,'uptime_end':up_end,'reset_start':reset0,'reset_end':reset1,
             'down_publish_mids_first':down_publish_mids[:3],'down_publish_mids_last':down_publish_mids[-3:],
             'up_mid_min':min([x for x in up_mids if x is not None],default=None),'up_mid_max':max([x for x in up_mids if x is not None],default=None),
             'up_mids_unique':len(set(up_mids))}
    EV.add(**summary)
    print('RING',name,'completed',completed,'fail',failures,'mqtt_target_bytes',mqtt_target_bytes,'msgs',mqtt_target_msgs,'elapsed',elapsed,'admin',len(admin),'ok',summary['admin_all_ok'])
    return summary,up_start,up_end

async def main():
    holder=Holder(await open_session())
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'),int(env('IOTHUB_CUSTOM_PORT')),name='r3e1'); pc.connect(8)
    pc.subscribe(UP_TOPIC,1,5); pc.subscribe(CUSTOM_RESP,1,5)
    res={}; windows={}
    sa,ua0,ua1=await run_ring(holder,uart,pc,'E01A_UART-BLE-MQTT',(2,4,1),ROUNDS)
    res['E01A']=sa; windows['E01A']=(ua0,ua1)
    # ensure BLE connected before route change
    c=await holder.reconnect()
    await set_routes(c,2,5,2,EV,'E01A_tmp_restore') if False else None
    sb,ub0,ub1=await run_ring(holder,uart,pc,'E01B_UART-MQTT-BLE',(4,1,2),ROUNDS)
    res['E01B']=sb; windows['E01B']=(ub0,ub1)
    c=await holder.reconnect(); await set_routes(c,2,5,2,EV,'E_restore_routes')
    await c.close(); uart.close(); pc.close()
    # parse serial dp_enq counts for stable windows
    await asyncio.sleep(2.5)
    text=open(SER,encoding='utf-8',errors='ignore').read()
    pub=parse_puback_lines(text)
    dp_checks={}
    for ring,(u0,u1) in windows.items():
        pre=[p for p in pub if p['dev_ms']<=u0]
        post=[p for p in pub if p['dev_ms']<=u1+5000]
        base=pre[-1]['dp_enq_bytes'] if pre else None
        end=post[-1]['dp_enq_bytes'] if post else None
        in_win=[p for p in pub if u0<p['dev_ms']<=u1+5000]
        delta=(end-base) if (base is not None and end is not None) else None
        dp_checks[ring]={'base_dp_enq':base,'end_dp_enq':end,'delta':delta,
                         'puback_lines_in_window':len(in_win),
                         'first_puback':in_win[0] if in_win else None,'last_puback':in_win[-1] if in_win else None,
                         'expected':{'E01A':ROUNDS*600,'E01B':ROUNDS*600}[ring],
                         'target_received':res[ring]['mqtt_target_bytes']}
    res['dp_enq_checks']=dp_checks
    res['ble_reconnects']=holder.reconnects
    EV.add(event='summary',phase='E01',results=res,windows=windows)
    print('SUMMARY',json.dumps({'E01A':{k:sa[k] for k in ('rounds_completed','failures','mqtt_target_bytes','mqtt_target_msgs','admin_all_ok','elapsed_s')},'E01B':{k:sb[k] for k in ('rounds_completed','failures','mqtt_target_bytes','mqtt_target_msgs','admin_all_ok','elapsed_s')},'dp_enq_checks':dp_checks,'ble_reconnects':holder.reconnects},ensure_ascii=False))
asyncio.run(main())
