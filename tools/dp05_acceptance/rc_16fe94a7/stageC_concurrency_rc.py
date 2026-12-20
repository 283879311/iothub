import asyncio, sys, json, time, hashlib, base64, re, os, threading, traceback
from pathlib import Path
from bleak import BleakClient
sys.path.insert(0, '/tmp/dp07c-rc-20261220')
from dp07a_lib import *

EV=Evidence('/tmp/dp07c-rc-20261220/evidence/stageC_rounds_rc.jsonl', reset=True)
EVCTL=Evidence('/tmp/dp07c-rc-20261220/evidence/stageC_control_rc.jsonl', reset=True)
RAW=Path('/tmp/dp07c-rc-20261220/evidence/stageC_raw'); RAW.mkdir(parents=True,exist_ok=True)
ROUNDS=10; BUDGET=6000

def redact_macs(s): return re.sub(r'(?i)(?<![0-9a-f])([0-9a-f]{2}:){5}[0-9a-f]{2}(?![0-9a-f])','<mac>',s)
def topic_role(topic):
    if topic==UP_TOPIC: return 'up'
    if topic==DOWN_TOPIC: return 'down'
    if topic==CUSTOM_RESP: return 'rpc_resp'
    return 'other'
class DiagBleClient(BleClient):
    def __init__(self, cli, address):
        super().__init__(cli, address); self.raw_notifs=[]; self.conn_gen=0
    def _on_data(self, _c, data):
        t=time.monotonic_ns(); b=bytes(data)
        self.raw_notifs.append({'seq':len(self.raw_notifs),'mono_ns':t,'len':len(b),'data':b,'sub_gen':self.subscription_generation,'conn_gen':self.conn_gen})
        super()._on_data(_c,data)
class DiagMqttPc(MqttPc):
    def __init__(self,*a,**kw):
        super().__init__(*a,**kw); self.raw_msgs=[]; self.mq_lock=threading.Lock(); self.conn_gen=0
    def _on_connect(self,client,userdata,flags,reason_code,properties):
        self.conn_gen+=1; super()._on_connect(client,userdata,flags,reason_code,properties)
    def _on_message(self,client,userdata,msg):
        t=time.monotonic_ns(); b=bytes(msg.payload)
        rec={'seq':len(self.raw_msgs),'mono_ns':t,'conn_gen':self.conn_gen,'topic':msg.topic,'len':len(b),'data':b,'qos':msg.qos,'mid':getattr(msg,'mid',None),'dup':bool(getattr(msg,'dup',False)),'retain':bool(msg.retain)}
        with self.mq_lock: self.raw_msgs.append(rec)
        super()._on_message(client,userdata,msg)
    def snapshot(self):
        with self.mq_lock: return list(self.raw_msgs)
class UartCapture:
    def __init__(self,uart):
        self.uart=uart; self.lock=threading.Lock(); self.segs=[]; self.out=bytearray(); self.running=False; self.thr=None; self.errors=[]
    def _run(self):
        while self.running:
            try: b=self.uart.ser.read(4096)
            except Exception as e:
                with self.lock: self.errors.append(f'{type(e).__name__}: {e}')
                break
            if b:
                t=time.monotonic_ns(); b=bytes(b)
                with self.lock:
                    self.segs.append({'mono_ns':t,'len':len(b),'data':b,'off':len(self.out)}); self.out.extend(b)
            else: time.sleep(0.001)
    def start(self):
        with self.lock: self.segs=[]; self.out=bytearray(); self.errors=[]
        self.running=True; self.thr=threading.Thread(target=self._run,daemon=True); self.thr.start()
    def total_len(self):
        with self.lock: return len(self.out)
    def slice_from(self,start):
        with self.lock: return bytes(self.out[start:]), len(self.out)
    def slice_segs(self,start,end):
        with self.lock:
            out=[]
            for s in self.segs:
                so=s['off']; eo=so+s['len']
                if eo<=start or so>=end: continue
                a=max(start,so); z=min(end,eo)
                out.append({'mono_ns':s['mono_ns'],'len':z-a,'off':so,'slice_off':a-so,'data':s['data'][a-so:z-so]})
            return out
    def errors_copy(self):
        with self.lock: return list(self.errors)
    def stop(self):
        self.running=False
        if self.thr: self.thr.join(2.0)

def analyze_pair(a,b):
    n=min(len(a),len(b)); intervals=[]; st=None; diff=0
    for i in range(n):
        if a[i]!=b[i]:
            diff+=1
            if st is None: st=i
        elif st is not None:
            intervals.append([st,i]); st=None
    if st is not None: intervals.append([st,n])
    first=intervals[0][0] if intervals else (None if len(a)==len(b) else n)
    last=None
    for i in range(n-1,-1,-1):
        if a[i]!=b[i]: last=i; break
    lcp=0
    while lcp<n and a[lcp]==b[lcp]: lcp+=1
    lcs=0
    while lcs<n and a[len(a)-1-lcs]==b[len(b)-1-lcs]: lcs+=1
    iv=[{'start':s,'end':e,'len':e-s,'a_hex':a[s:e].hex(),'b_hex':b[s:e].hex()} for s,e in intervals]
    return {'a_len':len(a),'b_len':len(b),'length_equal':len(a)==len(b),'a_sha256':sha256(a),'b_sha256':sha256(b),'first_diff':first,'last_diff':last,'diff_byte_count':diff,'diff_intervals':iv,'common_prefix_len':lcp,'common_suffix_len':lcs}
def measured_uart_write(uart,data):
    t0=time.monotonic_ns(); ret=uart.ser.write(data); t1=time.monotonic_ns(); uart.ser.flush(); t2=time.monotonic_ns()
    return {'type':'uart','t_before_ns':t0,'t_after_write_ns':t1,'t_after_flush_ns':t2,'input_len':len(data),'return_len':ret,'actual_write_len':ret}
async def measured_ble_write(c,data,chunk):
    t0=time.monotonic_ns(); written=0; chunks=[]
    for i in range(0,len(data),chunk):
        d=data[i:i+chunk]; await c.cli.write_gatt_char(DATA_RX,d,response=True); written+=len(d); chunks.append(len(d))
    t1=time.monotonic_ns()
    return {'type':'ble','t_before_ns':t0,'t_after_write_ns':t1,'elapsed_ns':t1-t0,'input_len':len(data),'return_len':written,'actual_write_len':written,'chunk':chunk,'chunk_count':len(chunks),'chunk_lens':chunks}
async def measured_mqtt_publish(pc,payload):
    t0=time.monotonic_ns()
    try:
        mid=await asyncio.to_thread(pc.publish,DOWN_TOPIC,payload,1,False,5)
        t1=time.monotonic_ns()
        return {'type':'mqtt_down','t_before_ns':t0,'t_after_write_ns':t1,'elapsed_ns':t1-t0,'input_len':len(payload),'return_len':len(payload),'actual_write_len':len(payload),'publish_count':1,'mid':mid}
    except Exception as e:
        t1=time.monotonic_ns()
        return {'type':'mqtt_down','t_before_ns':t0,'t_after_write_ns':t1,'input_len':len(payload),'return_len':0,'actual_write_len':0,'error':f'{type(e).__name__}: {e}'}
def parse_stats(text):
    pipes={}; bless=[]; pubs=[]
    for l in text.splitlines():
        m=re.match(r'I \((\d+)\) diag: pipe\[(\d)\] rx=(\d+) peak=(\d+) overrun=(\d+) tx=(\d+) drop=(\d+) busy_timeout=(\d+)',l)
        if m: pipes[int(m.group(2))]={'dev_ms':int(m.group(1)),'rx':int(m.group(3)),'peak':int(m.group(4)),'overrun':int(m.group(5)),'tx':int(m.group(6)),'drop':int(m.group(7)),'busy_timeout':int(m.group(8))}
        m=re.match(r'I \((\d+)\) diag: ble_tx blocks deferred=(\d+) partial=(\d+) resumed=(\d+)',l)
        if m: bless.append({'dev_ms':int(m.group(1)),'deferred':int(m.group(2)),'partial':int(m.group(3)),'resumed':int(m.group(4))})
        m=re.search(r'MQTT_EVENT_PUBLISHED: .*dp_enq_bytes=(\d+)\s+dp_fail_bytes=(\d+)',l)
        if m:
            dm=re.match(r'I \((\d+)\)',l); pubs.append({'dev_ms':int(dm.group(1)) if dm else None,'dp_enq_bytes':int(m.group(1)),'dp_fail_bytes':int(m.group(2))})
    return pipes,bless,pubs
def latest_pipe_state(min_dev=0,timeout=45):
    dl=time.time()+timeout
    while time.time()<dl:
        txt=serial_since(0); pipes,bless,pubs=parse_stats(txt)
        sel={p:v for p,v in pipes.items() if v['dev_ms']>min_dev}
        if len(sel)==3:
            mx=max(v['dev_ms'] for v in sel.values()); mn=min(v['dev_ms'] for v in sel.values())
            if mx-mn<1000:
                pf=[x for x in pubs if x['dev_ms'] is not None and x['dev_ms']>min_dev]
                if min_dev>0 and pubs and not pf: time.sleep(0.3); continue
                pub=(pf[-1] if min_dev>0 else (pubs[-1] if pubs else None))
                b=[x for x in bless if x['dev_ms']>min_dev]
                return {'pipe':sel,'ble_tx':(b[-1] if b else None),'puback':pub}
        time.sleep(0.3)
    return None
async def wait_pipe_state(min_dev=0,timeout=45):
    return await asyncio.to_thread(latest_pipe_state,min_dev,timeout)
def stats_delta(pre,post):
    if not pre or not post: return None
    d={}
    for p in ('0','1','2'):
        pp=pre.get('pipe',{}); qp=post.get('pipe',{})
        pv=pp.get(p,pp.get(int(p))); qv=qp.get(p,qp.get(int(p)))
        if pv is not None and qv is not None:
            d[p]={k:qv[k]-pv[k] for k in ('rx','peak','overrun','tx','drop','busy_timeout')}; d[p]['raw']=qv
    if pre.get('puback') and post.get('puback'):
        d['puback']={'dp_enq_bytes':post['puback']['dp_enq_bytes']-pre['puback']['dp_enq_bytes'],'dp_fail_bytes':post['puback']['dp_fail_bytes']-pre['puback']['dp_fail_bytes'],'raw':post['puback']}
    return d
def check_ring_stats(delta):
    if not delta: return False,{'error':'delta None'}
    checks={}
    for p in ('0','1','2'):
        d=delta.get(p) or {}
        checks[p]=bool(d.get('rx')==BUDGET and d.get('tx')==BUDGET and d.get('overrun')==0 and d.get('drop')==0 and d.get('busy_timeout')==0)
    pa=delta.get('puback') or {}
    checks['puback']=bool(pa.get('dp_enq_bytes')==BUDGET and pa.get('dp_fail_bytes')==0)
    return all(checks.values()),checks
async def tb_credentials_precheck():
    uuid=env('IOTHUB_TB_DEVICE_UUID',required=True); st,obj=tb_request('GET',f'/api/device/{uuid}/credentials')
    tok=env('IOTHUB_TB_TOKEN',required=True); cid=obj.get('credentialsId') if isinstance(obj,dict) else None
    return {'event':'tb_credentials_precheck','http_status':st,'credentials_type':(obj.get('credentialsType') if isinstance(obj,dict) else None),'id_matches_local_env':bool(cid==tok),'id_len':len(str(cid or '')),'ok':bool(st==200 and isinstance(obj,dict) and cid==tok and obj.get('credentialsType')=='ACCESS_TOKEN')}

async def main():
    c=None; pc=None; uart=None; cap=None; failed=None
    async def restore(reason):
        nonlocal c
        try:
            if c is None or not c.cli.is_connected:
                try:
                    if c is not None: await c.close()
                except Exception: pass
                c=await open_session()
            cfg=await c.v1('config.get',{'domains':['datapipe']},timeout=15); dp=(cfg.get('data') or {}).get('datapipe') or {}
            saved=dp.get('saved') or {}; want={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}
            if not all(saved.get(k)==v for k,v in want.items()):
                r=await c.v1('config.set',{'patch':want},timeout=20); EVCTL.add(event='restore_routes',response=mask(r),ok=bool(r.get('ok')))
            cfgv=await c.v1('config.get',{'domains':['datapipe']},timeout=15); dpv=(cfgv.get('data') or {}).get('datapipe') or {}
            EVCTL.add(event='restore_routes_readback',datapipe=dpv,ok=bool((dpv.get('saved') or {}).get('data_route_uart1')==2 and (dpv.get('saved') or {}).get('data_route_ble')==5 and (dpv.get('saved') or {}).get('data_route_mqtt')==2 and dpv.get('effective')==dpv.get('saved') and dpv.get('loopback') is False))
            cfgm=await c.v1('config.get',{'domains':['mqtt']},timeout=15); mq=(cfgm.get('data') or {}).get('mqtt') or {}
            if not (mq.get('mqtt_backend')=='tb_selfhost' and mq.get('mqtt_port')==21883 and mq.get('mqtt_token_set') is True and mq.get('connected') is True):
                rt=await restore_tb(c); EVCTL.add(event='restore_tb',**rt)
            cfgm2=await c.v1('config.get',{'domains':['mqtt']},timeout=15); mq2=(cfgm2.get('data') or {}).get('mqtt') or {}
            stm=await c.v1('device.status',{},timeout=15); md=((stm.get('data') or {}).get('mqtt') or {})
            EVCTL.add(event='restore_tb_readback',mqtt=mask_net(mq2),status_mqtt=md,ok=bool(mq2.get('mqtt_backend')=='tb_selfhost' and mq2.get('mqtt_port')==21883 and mq2.get('mqtt_token_set') is True and md.get('connected') is True))
            EVCTL.add(event='restore_done',reason=reason)
        except Exception as e:
            EVCTL.add(event='restore_error',reason=reason,error=f'{type(e).__name__}: {e}')
    try:
        serial_mark=serial_size(); addr=env('IOTHUB_BLE_ADDR',required=True)
        cli=BleakClient(addr,timeout=15); await cli.connect(); c=DiagBleClient(cli,addr); c.conn_gen=1
        await cli.start_notify(CMD_TX,c._on_cmd); await cli.start_notify(DATA_TX,c._on_data); await asyncio.sleep(0.15); await c.login()
        await check_identity(c,EVCTL)
        st=await c.v1('device.status',{},timeout=15); sd=st.get('data') or {}; ble=(sd.get('ble') or {})
        seg=serial_since(serial_mark); policy=[redact_macs(l) for l in seg.splitlines() if 'conn params policy' in l or 'central connected' in l or 'data TX subscribe' in l]
        EVCTL.add(event='ble_connection',ble_mtu=ble.get('mtu'),ble_connected=ble.get('connected'),uptime_ms=sd.get('uptime_ms'),reset_reason=sd.get('reset_reason'),subscription_generation=c.subscription_generation,conn_gen=c.conn_gen,policy_lines=policy)
        tbc=await tb_credentials_precheck(); EVCTL.add(**tbc)
        if not tbc['ok']: raise RuntimeError('TB credential recovery precheck failed')
        pc=DiagMqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='r11d')
        pc.connect(8); sub=pc.subscribe(UP_TOPIC,1,5); await asyncio.sleep(0.4)
        pre_msgs=pc.snapshot(); up_pre=[m for m in pre_msgs if m['topic']==UP_TOPIC]; retained=[m for m in up_pre if m['retain']]; pre_non=[m for m in up_pre if not m['retain']]
        EVCTL.add(event='mqtt_preflight',sub=sub,conn_gen=pc.conn_gen,retained_count=len(retained),pre_nonretained_count=len(pre_non),retained=[{'seq':m['seq'],'len':m['len'],'sha256':sha256(m['data'])} for m in retained],pre_nonretained=[{'seq':m['seq'],'len':m['len'],'sha256':sha256(m['data'])} for m in pre_non])
        if len(retained) or len(pre_non): raise RuntimeError(f'custom UP residual before switch retained={len(retained)} nonret={len(pre_non)}')
        sw=await ensure_custom(c); EVCTL.add(event='custom_backend',**sw)
        uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
        if int(uart.ser.baudrate)!=115200 or uart.ser.bytesize!=8 or uart.ser.parity!='N' or uart.ser.stopbits!=1: raise RuntimeError('host UART config mismatch')
        await asyncio.to_thread(uart.flush_input)
        cap=UartCapture(uart); cap.start(); await asyncio.sleep(0.3)
        pre_u,pre_u_total=cap.slice_from(0); pre_ble_bytes=b''.join(x['data'] for x in c.raw_notifs); pre_ble_buf=c.take_data(); pre_ble_seq=len(c.raw_notifs)
        pre_up_all=pc.snapshot(); pre_up=[m for m in pre_up_all if m['topic']==UP_TOPIC]
        EVCTL.add(event='pre_drain',ble_len=len(pre_ble_bytes),ble_buf_len=len(pre_ble_buf),ble_raw_count=pre_ble_seq,mq_up_count=len(pre_up),uart_len=len(pre_u),uart_capture_errors=cap.errors_copy())
        if len(pre_ble_bytes) or len(pre_ble_buf) or len(pre_up) or len(pre_u): raise RuntimeError(f'pre-test residual ble={len(pre_ble_bytes)} buf={len(pre_ble_buf)} mq_up={len(pre_up)} uart={len(pre_u)}')
        prev=None
        def set_prev(ring,tr,rd,ble_end,mq_end,u_end):
            nonlocal prev; prev={'ring':ring,'trial':tr,'rd':rd,'ble_end':ble_end,'mq_end':mq_end,'u_end':u_end}
        async def check_late():
            nonlocal failed,prev
            if prev is None: return None
            await asyncio.sleep(0.05)
            ble_late_raw=c.raw_notifs[prev['ble_end']:]; ble_late_buf=c.take_data()
            mq_all=pc.snapshot(); mq_late=[m for m in mq_all[prev['mq_end']:] if m['topic']==UP_TOPIC]
            u_late,_=cap.slice_from(prev['u_end'])
            if len(ble_late_raw)==0 and len(ble_late_buf)==0 and len(mq_late)==0 and len(u_late)==0: return None
            rd=prev['rd']; (rd/'late_between_rounds_ble.bin').write_bytes(ble_late_buf)
            (rd/'late_between_rounds_ble.jsonl').write_text('\n'.join(json.dumps({'seq':x['seq'],'mono_ns':x['mono_ns'],'len':x['len'],'data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False) for x in ble_late_raw)+('\n' if ble_late_raw else ''),encoding='utf-8')
            (rd/'late_between_rounds_mqtt_up.jsonl').write_text('\n'.join(json.dumps({'seq':m['seq'],'mono_ns':m['mono_ns'],'len':m['len'],'data_b64':base64.b64encode(m['data']).decode()},ensure_ascii=False) for m in mq_late)+('\n' if mq_late else ''),encoding='utf-8')
            (rd/'late_between_rounds_uart.bin').write_bytes(u_late)
            rec={'event':'late_between_rounds_failure','previous_ring':prev['ring'],'previous_round':prev['trial'],'ble_len':len(ble_late_buf),'ble_raw_count':len(ble_late_raw),'mqtt_up_count':len(mq_late),'uart_len':len(u_late),'uart_sha256':sha256(u_late),'raw_dir':str(rd),'uart_capture_errors':cap.errors_copy()}
            EV.add(**rec); EVCTL.add(event='late_between_rounds_failure',record=rec); failed=rec; return rec
        stats_pre=await wait_pipe_state(0,45); EVCTL.add(event='stats_pre',snapshot=stats_pre,available=stats_pre is not None)
        async def capture_stats_after(label):
            up=await status_up(c); stt=await wait_pipe_state(up,45)
            if stt is not None:
                txt=serial_since(0); pipes,bless,pubs=parse_stats(txt)
                pf=[x for x in pubs if x['dev_ms'] is not None and x['dev_ms']>up]
                if pf: stt['puback']=pf[-1]
            return stt
        async def run_ring(ring,route):
            nonlocal failed,prev
            short='E01A' if ring.startswith('E01A') else 'E01B'
            await set_routes_ble(c,*route,f'R11_D_{short}_route',EVCTL); await asyncio.sleep(0.15)
            stt=await c.v1('device.status',{},timeout=10); mtu=((stt.get('data') or {}).get('ble') or {}).get('mtu') or 256; bchunk=max(20,min(240,mtu-3))
            ring_pre=stats_pre if short=='E01A' else ring_stats_holder.get('Bpre')
            admin=[]; completed=0; total_sent=0; total_got=0; round_recs=[]; ring_t0=time.monotonic_ns()
            for tr in range(ROUNDS):
                if failed: break
                lt=await check_late()
                if lt: break
                p_u=make_payload(600,f'R11|D|{short}|U|R{tr:03d}|',seed=f'r11d-{short}-u-{tr}')
                p_b=make_payload(600,f'R11|D|{short}|B|R{tr:03d}|',seed=f'r11d-{short}-b-{tr}')
                p_m=make_payload(600,f'R11|D|{short}|M|R{tr:03d}|',seed=f'r11d-{short}-m-{tr}')
                if short=='E01A': exp_ble,exp_uart,exp_mqtt=p_u,p_m,p_b
                else: exp_ble,exp_uart,exp_mqtt=p_m,p_b,p_u
                rd=RAW/short/f'round{tr:03d}'; rd.mkdir(parents=True,exist_ok=True)
                ble_start=len(c.raw_notifs); mq_start=len(pc.snapshot()); mq_conn_gen=pc.conn_gen; u_start=cap.total_len(); ble_subgen=c.subscription_generation; ble_conngen=c.conn_gen
                if len(c.data_buf)!=0: raise RuntimeError(f'BLE data_buf not empty at {short} R{tr}')
                t0=time.monotonic_ns()
                u_task=asyncio.create_task(asyncio.to_thread(measured_uart_write,uart,p_u))
                b_task=asyncio.create_task(measured_ble_write(c,p_b,bchunk))
                m_task=asyncio.create_task(measured_mqtt_publish(pc,p_m))
                wu,wb,wm=await asyncio.gather(u_task,b_task,m_task,return_exceptions=True)
                if isinstance(wu,Exception): wu={'type':'uart','error':f'{type(wu).__name__}: {wu}','return_len':0,'actual_write_len':0}
                if isinstance(wb,Exception): wb={'type':'ble','error':f'{type(wb).__name__}: {wb}','return_len':0,'actual_write_len':0}
                if isinstance(wm,Exception): wm={'type':'mqtt_down','error':f'{type(wm).__name__}: {wm}','return_len':0,'actual_write_len':0}
                send_done_ns=time.monotonic_ns()
                deadline=t0+5_000_000_000; reached_ns=None; timeout=False
                while time.monotonic_ns()<deadline:
                    ub,_=cap.slice_from(u_start)
                    bnow=b''.join(x['data'] for x in c.raw_notifs[ble_start:])
                    mnow=b''.join(m['data'] for m in pc.snapshot()[mq_start:] if m['topic']==UP_TOPIC and not m['retain'] and m['conn_gen']==mq_conn_gen)
                    if len(ub)>=600 and len(bnow)>=600 and len(mnow)>=600:
                        reached_ns=time.monotonic_ns(); break
                    await asyncio.sleep(0.001)
                if reached_ns is None: timeout=True
                await asyncio.sleep(0.1)
                end_ns=time.monotonic_ns()
                ble_buf=c.take_data(); ble_end=len(c.raw_notifs); mq_all_end=pc.snapshot(); mq_end=len(mq_all_end); u_round_bytes,u_end_total=cap.slice_from(u_start); u_segs=cap.slice_segs(u_start,u_end_total)
                ble_round=list(c.raw_notifs[ble_start:ble_end]); ble_bytes=b''.join(x['data'] for x in ble_round)
                mq_round_all=list(mq_all_end[mq_start:mq_end])
                mq_up=[m for m in mq_round_all if m['topic']==UP_TOPIC and not m['retain'] and m['conn_gen']==mq_conn_gen]
                mq_bytes=b''.join(m['data'] for m in mq_up)
                mq_ret=[m for m in mq_round_all if m['topic']==UP_TOPIC and (m['retain'] or m['conn_gen']!=mq_conn_gen)]
                mq_other=[m for m in mq_round_all if m['topic']!=UP_TOPIC]
                an_b=analyze_pair(exp_ble,ble_bytes); an_u=analyze_pair(exp_uart,u_round_bytes); an_m=analyze_pair(exp_mqtt,mq_bytes)
                tail_b=ble_bytes[600:] if len(ble_bytes)>600 else b''; tail_u=u_round_bytes[600:] if len(u_round_bytes)>600 else b''; tail_m=mq_bytes[600:] if len(mq_bytes)>600 else b''
                writes_ok=bool(wu.get('actual_write_len')==600 and wb.get('actual_write_len')==600 and wm.get('actual_write_len')==600 and 'error' not in wu and 'error' not in wb and 'error' not in wm)
                ok=bool(not timeout and writes_ok and an_b['length_equal'] and an_b['first_diff'] is None and an_u['length_equal'] and an_u['first_diff'] is None and an_m['length_equal'] and an_m['first_diff'] is None and len(tail_b)==0 and len(tail_u)==0 and len(tail_m)==0 and len(mq_ret)==0 and len(mq_other)==0 and len(cap.errors_copy())==0 and ble_buf==ble_bytes and c.cli.is_connected and pc.connected.is_set() and pc.conn_gen==mq_conn_gen and c.subscription_generation==ble_subgen and c.conn_gen==ble_conngen)
                (rd/'sent_uart.bin').write_bytes(p_u); (rd/'sent_ble.bin').write_bytes(p_b); (rd/'sent_mqtt.bin').write_bytes(p_m)
                (rd/'uart_target.bin').write_bytes(u_round_bytes); (rd/'uart_tail.bin').write_bytes(tail_u); (rd/'ble_target.bin').write_bytes(ble_bytes); (rd/'ble_tail.bin').write_bytes(tail_b); (rd/'ble_buffer.bin').write_bytes(ble_buf); (rd/'mqtt_target.bin').write_bytes(mq_bytes); (rd/'mqtt_tail.bin').write_bytes(tail_m)
                (rd/'uart_read_segments.jsonl').write_text('\n'.join(json.dumps({'seg_index':i,'mono_ns':s['mono_ns'],'rel_ns':s['mono_ns']-t0,'global_off':s['off'],'slice_off':s['slice_off'],'len':s['len'],'sha256':hashlib.sha256(s['data']).hexdigest(),'data_b64':base64.b64encode(s['data']).decode()},ensure_ascii=False) for i,s in enumerate(u_segs))+('\n' if u_segs else ''),encoding='utf-8')
                (rd/'ble_notifications.jsonl').write_text('\n'.join(json.dumps({'notif_index':i,'global_seq':x['seq'],'mono_ns':x['mono_ns'],'rel_ns':x['mono_ns']-t0,'len':x['len'],'sha256':hashlib.sha256(x['data']).hexdigest(),'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen'],'data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False) for i,x in enumerate(ble_round))+('\n' if ble_round else ''),encoding='utf-8')
                (rd/'mqtt_messages.jsonl').write_text('\n'.join(json.dumps({'msg_index':i,'global_seq':m['seq'],'mono_ns':m['mono_ns'],'rel_ns':m['mono_ns']-t0,'conn_gen':m['conn_gen'],'topic_role':topic_role(m['topic']),'qos':m['qos'],'mid':m['mid'],'dup':m['dup'],'retain':m['retain'],'len':m['len'],'sha256':hashlib.sha256(m['data']).hexdigest(),'data_b64':base64.b64encode(m['data']).decode()},ensure_ascii=False) for i,m in enumerate(mq_round_all))+('\n' if mq_round_all else ''),encoding='utf-8')
                rec={'event':'round','ring':short,'route':list(route),'round':tr,'ok':ok,'timeout':timeout,'t_start_ns':t0,'send_done_rel_ns':send_done_ns-t0,'reached_rel_ns':(reached_ns-t0 if reached_ns is not None else None),'elapsed_rel_ns':end_ns-t0,
                     'sent_lens':{'uart':len(p_u),'ble':len(p_b),'mqtt':len(p_m)},'sent_sha256':{'uart':sha256(p_u),'ble':sha256(p_b),'mqtt':sha256(p_m)},
                     'expected_target_sha256':{'ble':sha256(exp_ble),'uart':sha256(exp_uart),'mqtt':sha256(exp_mqtt)},
                     'writes':{'uart':wu,'ble':wb,'mqtt':wm},'writes_ok':writes_ok,
                     'target':{'ble':{'len':len(ble_bytes),'sha256':sha256(ble_bytes),'compare':an_b,'tail_len':len(tail_b),'tail_sha256':sha256(tail_b),'notify_count':len(ble_round),'notify_lens':[x['len'] for x in ble_round],'notify_rel_ns':[x['mono_ns']-t0 for x in ble_round]},
                               'uart':{'len':len(u_round_bytes),'sha256':sha256(u_round_bytes),'compare':an_u,'tail_len':len(tail_u),'tail_sha256':sha256(tail_u),'segment_count':len(u_segs),'segment_lens':[s['len'] for s in u_segs],'segment_rel_ns':[s['mono_ns']-t0 for s in u_segs]},
                               'mqtt':{'len':len(mq_bytes),'sha256':sha256(mq_bytes),'compare':an_m,'tail_len':len(tail_m),'tail_sha256':sha256(tail_m),'msg_count':len(mq_up),'msg_lens':[m['len'] for m in mq_up],'msg_rel_ns':[m['mono_ns']-t0 for m in mq_up]}},
                     'mqtt_retained_round':[{'seq':m['seq'],'len':m['len'],'sha256':sha256(m['data'])} for m in mq_ret],'mqtt_other_count':len(mq_other),
                     'ble_callback_equals_buffer':bool(ble_buf==ble_bytes),'ble_buffer_sha256':sha256(ble_buf),'uart_capture_errors':cap.errors_copy(),'raw_dir':str(rd)}
                (rd/'round_record.json').write_text(json.dumps(rec,ensure_ascii=False,indent=1),encoding='utf-8')
                EV.add(**rec); round_recs.append(rec)
                total_sent+=1800; total_got+=len(ble_bytes)+len(u_round_bytes)+len(mq_bytes)
                if not ok:
                    failed=rec; EV.add(event='first_failure',ring=short,round=tr,record=rec); print('D FAIL',short,tr,'timeout',timeout,'writes_ok',writes_ok,'ble',len(ble_bytes),an_b['first_diff'],'uart',len(u_round_bytes),an_u['first_diff'],'mqtt',len(mq_bytes),an_m['first_diff'],flush=True); break
                completed+=1
                set_prev(short,tr,rd,ble_end,mq_end,u_end_total)
                if (tr+1)%5==0:
                    t1=time.monotonic_ns()
                    try:
                        sr=await c.v1('device.info',{},timeout=5); ok_cmd=bool(sr.get('ok') and (sr.get('data') or {}).get('build_sha')==EXPECT_SHA and (sr.get('data') or {}).get('device_id')==EXPECT_DEV)
                    except Exception as e:
                        sr={'error':f'{type(e).__name__}: {e}'}; ok_cmd=False
                    lat_ms=round((time.monotonic_ns()-t1)/1e6,2)
                    admin.append({'after_round':tr,'latency_ms':lat_ms,'ok':ok_cmd,'response_ok':bool(sr.get('ok')),'error':(sr.get('error') if isinstance(sr,dict) and 'error' in sr else None)})
                    EV.add(event='admin_cmd',ring=short,after_round=tr,latency_ms=lat_ms,ok=ok_cmd)
                    if not ok_cmd:
                        failed={'event':'admin_failure','ring':short,'round':tr,'record':admin[-1]}; EV.add(**failed); break
            if failed:
                return None,round_recs,admin,completed,total_sent,total_got
            # late check after final round before stats wait
            lt=await check_late()
            if lt: return None,round_recs,admin,completed,total_sent,total_got
            stats_post=await capture_stats_after(short)
            delta=stats_delta(ring_pre,stats_post) if ring_pre else None
            stats_ok,checks=check_ring_stats(delta) if stats_post else (False,{'error':'no post snapshot'})
            EVCTL.add(event='ring_stats',ring=short,pre=ring_pre,post=stats_post,delta=delta,expected={'pipes':{'0':{'rx':BUDGET,'tx':BUDGET},'1':{'rx':BUDGET,'tx':BUDGET},'2':{'rx':BUDGET,'tx':BUDGET}},'puback':{'dp_enq_bytes':BUDGET,'dp_fail_bytes':0}},checks=checks,stats_ok=stats_ok)
            if not stats_ok: failed={'event':'ring_stats_anomaly','ring':short,'checks':checks,'delta':delta}; EV.add(**failed)
            res={'event':'ring_summary','ring':short,'route':list(route),'rounds_requested':ROUNDS,'rounds_completed':completed,'total_sent_bytes':total_sent,'total_got_bytes':total_got,'admin_cmds':len(admin),'admin_all_ok':all(x['ok'] for x in admin),'admin_max_latency_ms':max([x['latency_ms'] for x in admin],default=0),'admin_latencies':admin,'elapsed_s':round((time.monotonic_ns()-ring_t0)/1e9,3),'stats_ok':stats_ok,'ok':bool(completed==ROUNDS and len(admin)==(ROUNDS//5) and all(x['ok'] for x in admin) and stats_ok)}
            EV.add(**res); EVCTL.add(**res)
            print('RING',short,'ok',res['ok'],'rounds',completed,'sent',total_sent,'got',total_got,'admin',len(admin),'maxms',res['admin_max_latency_ms'],'stats_ok',stats_ok,flush=True)
            return stats_post,round_recs,admin,completed,total_sent,total_got
        ring_stats_holder={}
        # E01A
        postA=await run_ring('E01A_UART-BLE-MQTT',(2,4,1)) if failed is None else None
        a_ok=bool(failed is None and postA and postA[0] is not None)
        if not a_ok and failed is None:
            failed={'event':'ring_failure','ring':'E01A'}; EV.add(**failed)
        # capture stats after failure if possible
        if failed is not None and (postA is None or postA[0] is None):
            try:
                sp=await capture_stats_after('E01A_failed'); EVCTL.add(event='stats_after_failure',ring='E01A',post=sp,pre=stats_pre,delta=stats_delta(stats_pre,sp))
            except Exception as e: EVCTL.add(event='stats_after_failure_error',error=f'{type(e).__name__}: {e}')
        b_ok=False; b_res=None
        if a_ok:
            ring_stats_holder['Bpre']=postA[0]
            b_res=await run_ring('E01B_UART-MQTT-BLE',(4,1,2))
            b_ok=bool(failed is None and b_res and b_res[0] is not None)
            if not b_ok and failed is None:
                failed={'event':'ring_failure','ring':'E01B'}; EV.add(**failed)
            if failed is not None and (b_res is None or b_res[0] is None):
                try:
                    sp=await capture_stats_after('E01B_failed'); EVCTL.add(event='stats_after_failure',ring='E01B',post=sp,pre=ring_stats_holder.get('Bpre'),delta=stats_delta(ring_stats_holder.get('Bpre'),sp))
                except Exception as e: EVCTL.add(event='stats_after_failure_error',error=f'{type(e).__name__}: {e}')
        else:
            EV.add(event='E01B_not_run',reason='E01A_failed_or_incomplete')
        overall=bool(a_ok and b_ok and failed is None)
        EVCTL.add(event='summary',phase='C_E01A_E01B_rc',overall_ok=overall,E01A_ok=a_ok,E01B_ok=b_ok,E01B_executed=bool(a_ok),failed=failed is not None,
                  note='E01A route 2/4/1 and E01B route 4/1/2 each 10 rounds x 3 sources x 600 B = 18000 B per ring (36000 B total), 2 BLE device.info management queries per ring (every 5 rounds); raw per-round three-source and three-target segments/tails saved; E01B skipped when E01A failed.')
        print('SUMMARY',json.dumps({'overall_ok':overall,'E01A_ok':a_ok,'E01B_ok':b_ok,'E01B_executed':bool(a_ok),'failed':failed is not None},ensure_ascii=False),flush=True)
        return overall
    except Exception as e:
        failed={'event':'exception','error':f'{type(e).__name__}: {e}','traceback':traceback.format_exc()}; EVCTL.add(**failed); print('EXCEPTION',failed['error'],flush=True); traceback.print_exc(); return False
    finally:
        if cap is not None:
            try: cap.stop()
            except Exception: pass
        if uart is not None:
            try: uart.close()
            except Exception: pass
        await restore('script_end')
        if pc is not None:
            try: pc.close()
            except Exception: pass
        if c is not None:
            try: await c.close()
            except Exception: pass
ok=asyncio.run(main()); sys.exit(0 if ok else 2)
