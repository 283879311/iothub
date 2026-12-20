import asyncio, sys, json, time, hashlib, base64, re, os, threading, traceback
from pathlib import Path
from bleak import BleakClient
sys.path.insert(0, '/tmp/dp07c-r11-20261220')
from dp07a_lib import *

EV=Evidence('/tmp/dp07c-r11-20261220/evidence/stageB_rounds_r11.jsonl', reset=True)
EVCTL=Evidence('/tmp/dp07c-r11-20261220/evidence/stageB_control_r11.jsonl', reset=True)
RAW=Path('/tmp/dp07c-r11-20261220/evidence/stageB_raw'); RAW.mkdir(parents=True, exist_ok=True)
TRIALS=3; EXPECT_UART=128; EXPECT_BLE=3328; EXPECT_MQTT=3328

def redact_macs(s): return re.sub(r'(?i)(?<![0-9a-f])([0-9a-f]{2}:){5}[0-9a-f]{2}(?![0-9a-f])','<mac>',s)
class DiagBleClient(BleClient):
    def __init__(self, cli, address):
        super().__init__(cli, address); self.raw_notifs=[]; self.conn_gen=0
    def _on_data(self, _c, data):
        t=time.monotonic_ns()
        b=bytes(data)
        self.raw_notifs.append({'seq':len(self.raw_notifs),'mono_ns':t,'len':len(b),'data':b,'sub_gen':self.subscription_generation,'conn_gen':self.conn_gen})
        super()._on_data(_c,data)
class DiagMqttPc(MqttPc):
    def __init__(self,*a,**kw):
        super().__init__(*a,**kw); self.raw_msgs=[]; self.mq_lock=threading.Lock(); self.conn_gen=0
    def _on_connect(self,client,userdata,flags,reason_code,properties):
        self.conn_gen+=1; super()._on_connect(client,userdata,flags,reason_code,properties)
    def _on_message(self,client,userdata,msg):
        t=time.monotonic_ns()
        b=bytes(msg.payload)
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
        with self.lock:
            b=bytes(self.out[start:]); return b, len(self.out)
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
    ctx=None
    if first is not None and first<n:
        lo=max(0,first-16); hi=min(max(len(a),len(b)),first+16)
        ctx={'a_hex':a[lo:min(hi,len(a))].hex(),'b_hex':b[lo:min(hi,len(b))].hex(),'first_offset_in_window':first-lo}
    return {'a_len':len(a),'b_len':len(b),'length_equal':len(a)==len(b),'a_sha256':sha256(a),'b_sha256':sha256(b),'first_diff':first,'last_diff':last,'diff_byte_count':diff,'diff_intervals':iv,'common_prefix_len':lcp,'common_suffix_len':lcs,'first_diff_context16':ctx}

def measured_uart_write(uart,data):
    t0=time.monotonic_ns(); ret=uart.ser.write(data); t1=time.monotonic_ns(); uart.ser.flush(); t2=time.monotonic_ns()
    return {'type':'uart','t_before_ns':t0,'return_len':ret,'t_after_write_ns':t1,'t_after_flush_ns':t2,'input_len':len(data),'actual_write_len':ret}
async def measured_ble_write(c,data,chunk=64):
    t0=time.monotonic_ns(); written=0; chunks=[]
    for i in range(0,len(data),chunk):
        d=data[i:i+chunk]; await c.cli.write_gatt_char(DATA_RX,d,response=True); written+=len(d); chunks.append(len(d))
    t1=time.monotonic_ns()
    return {'type':'ble','t_before_ns':t0,'t_after_write_ns':t1,'elapsed_ns':t1-t0,'input_len':len(data),'return_len':written,'actual_write_len':written,'chunk':chunk,'chunk_count':len(chunks),'chunk_lens':chunks}
def topic_role(topic):
    if topic==UP_TOPIC: return 'up'
    if topic==DOWN_TOPIC: return 'down'
    return 'other'
def filter_mq(snapshot,start,conn_gen):
    up=[]; retained=[]; other=[]
    for m in snapshot[start:]:
        if m['topic']!=UP_TOPIC: other.append(m); continue
        if m['retain'] or m['conn_gen']!=conn_gen: retained.append(m); continue
        up.append(m)
    return up,retained,other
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
                b=[x for x in bless if x['dev_ms']>min_dev]
                pf=[x for x in pubs if x['dev_ms'] is not None and x['dev_ms']>min_dev]
                if min_dev>0 and pubs and not pf:
                    time.sleep(0.3); continue
                pub=(pf[-1] if min_dev>0 else (pubs[-1] if pubs else None))
                return {'pipe':sel,'ble_tx':(b[-1] if b else None),'puback':pub}
        time.sleep(0.3)
    return None
async def wait_pipe_state(min_dev=0,timeout=45):
    return await asyncio.to_thread(latest_pipe_state,min_dev,timeout)
def stats_delta(pre,post):
    if not pre or not post: return None
    d={}
    for p in (0,1,2):
        pk=str(p)
        pre_pipe=pre.get('pipe',{})
        post_pipe=post.get('pipe',{})
        pre_v=pre_pipe.get(pk, pre_pipe.get(p))
        post_v=post_pipe.get(pk, post_pipe.get(p))
        if pre_v is not None and post_v is not None:
            d[pk]={k:post_v[k]-pre_v[k] for k in ('rx','peak','overrun','tx','drop','busy_timeout')}
            d[pk]['raw']=post_v
    if pre.get('puback') and post.get('puback'):
        d['puback']={'dp_enq_bytes':post['puback']['dp_enq_bytes']-pre['puback']['dp_enq_bytes'],'dp_fail_bytes':post['puback']['dp_fail_bytes']-pre['puback']['dp_fail_bytes'],'raw':post['puback']}
    return d
def expected_stats():
    return {'0':{'rx':9984,'tx':384},'1':{'rx':384,'tx':9984},'2':{'rx':0,'tx':9984},'puback':{'dp_enq_bytes':9984,'dp_fail_bytes':0}}
def check_stats(delta):
    exp=expected_stats()
    if not delta: return False,{'error':'delta None'}
    checks={}
    for p in ('0','1','2'):
        d=delta.get(p) or {}
        checks[p]=bool(d.get('rx')==exp[p]['rx'] and d.get('tx')==exp[p]['tx'] and d.get('overrun')==0 and d.get('drop')==0 and d.get('busy_timeout')==0)
    pa=delta.get('puback') or {}
    checks['puback']=bool(pa.get('dp_enq_bytes')==exp['puback']['dp_enq_bytes'] and pa.get('dp_fail_bytes')==exp['puback']['dp_fail_bytes'])
    return all(checks.values()),checks
async def tb_credentials_precheck():
    uuid=env('IOTHUB_TB_DEVICE_UUID',required=True); st,obj=tb_request('GET',f'/api/device/{uuid}/credentials')
    tok=env('IOTHUB_TB_TOKEN',required=True); cid=obj.get('credentialsId') if isinstance(obj,dict) else None
    ok=bool(st==200 and isinstance(obj,dict) and cid==tok and obj.get('credentialsType')=='ACCESS_TOKEN')
    return {'event':'tb_credentials_precheck','http_status':st,'credentials_type':(obj.get('credentialsType') if isinstance(obj,dict) else None),'id_matches_local_env':bool(cid==tok),'id_len':len(str(cid or '')),'ok':ok}

def first_cross_ns(segs,expected):
    cum=0
    for s in segs:
        cum+=s['len']
        if cum>=expected: return s['mono_ns'],cum
    return None,cum

async def main():
    c=None; pc=None; uart=None; cap=None; failed=None
    async def restore():
        nonlocal c
        try:
            if c is None or not c.cli.is_connected:
                try:
                    if c is not None: await c.close()
                except Exception: pass
                c=await open_session()
            cfg=await c.v1('config.get',{'domains':['datapipe']},timeout=15); dp=(cfg.get('data') or {}).get('datapipe') or {}
            saved=dp.get('saved') or {}
            want={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}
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
            EVCTL.add(event='restore_done')
        except Exception as e:
            EVCTL.add(event='restore_error',error=f'{type(e).__name__}: {e}')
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
        pc=DiagMqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='r11b')
        pc.connect(8); suback=pc.subscribe(UP_TOPIC,1,5); await asyncio.sleep(0.4)
        pre_msgs=pc.snapshot(); retained=[m for m in pre_msgs if m['retain']]; pre_non=[m for m in pre_msgs if not m['retain']]
        EVCTL.add(event='mqtt_preflight',suback=suback,conn_gen=pc.conn_gen,retained_count=len(retained),retained=[{'seq':m['seq'],'len':m['len'],'sha256':sha256(m['data']),'qos':m['qos'],'mid':m['mid'],'dup':m['dup'],'retain':m['retain'],'data_b64':base64.b64encode(m['data']).decode()} for m in retained],pre_test_msg_count=len(pre_msgs),pre_nonretained_count=len(pre_non),pre_nonretained=[{'seq':m['seq'],'len':m['len'],'sha256':sha256(m['data'])} for m in pre_non])
        if len(retained)!=0 or len(pre_non)!=0: raise RuntimeError(f'custom MQTT residual before switch: retained={len(retained)} nonretained={len(pre_non)}')
        sw=await ensure_custom(c); EVCTL.add(event='custom_backend',**sw)
        dp=await set_routes_ble(c,6,1,0,'R11_B_CR03_route_6_1_0',EVCTL); await asyncio.sleep(0.2)
        uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
        if int(uart.ser.baudrate)!=115200 or uart.ser.bytesize!=8 or uart.ser.parity!='N' or uart.ser.stopbits!=1: raise RuntimeError('host UART config mismatch')
        await asyncio.to_thread(uart.flush_input)
        cap=UartCapture(uart); cap.start()
        await asyncio.sleep(0.3)
        c.clear_data(); pre_ble=c.take_data(); pre_ble_seq=len(c.raw_notifs)
        pre_mq_all=pc.snapshot(); pre_mq_up,pre_mq_ret,pre_mq_oth=filter_mq(pre_mq_all,0,pc.conn_gen)
        pre_u,pre_u_total=cap.slice_from(0)
        EVCTL.add(event='pre_test_drain',ble_len=len(pre_ble),ble_sha256=sha256(pre_ble),ble_raw_count=pre_ble_seq,mq_total=len(pre_mq_all),mq_up_count=len(pre_mq_up),mq_retained=len(pre_mq_ret),mq_other=len(pre_mq_oth),uart_len=len(pre_u),uart_sha256=sha256(pre_u),uart_capture_errors=cap.errors_copy())
        if len(pre_ble) or len(pre_mq_up) or len(pre_mq_ret) or len(pre_u): raise RuntimeError(f'pre-test residual ble={len(pre_ble)} mqup={len(pre_mq_up)} mqret={len(pre_mq_ret)} uart={len(pre_u)}')
        stats_pre=await wait_pipe_state(0,45)
        EVCTL.add(event='stats_pre',snapshot=stats_pre,available=stats_pre is not None)
        pre_rd=RAW/'pre_test_drain'; pre_rd.mkdir(parents=True,exist_ok=True)
        prev={'label':'pre_test_drain','r':None,'ble_end':pre_ble_seq,'mq_end':len(pre_mq_all),'u_end':pre_u_total,'rd':pre_rd}
        async def check_late():
            nonlocal failed,prev
            if prev is None: return None
            await asyncio.sleep(0.05)
            ble_late_raw=c.raw_notifs[prev['ble_end']:]
            ble_late_buf=c.take_data()
            mq_all=pc.snapshot(); mq_late_all=mq_all[prev['mq_end']:]
            mq_late_up,mq_late_ret,mq_late_oth=filter_mq(mq_all,prev['mq_end'],pc.conn_gen)
            u_late,u_now=cap.slice_from(prev['u_end'])
            if len(ble_late_buf)==0 and len(ble_late_raw)==0 and len(mq_late_all)==0 and len(u_late)==0: return None
            rd=prev['rd']; (rd/'late_between_rounds_ble.bin').write_bytes(ble_late_buf)
            (rd/'late_between_rounds_ble.jsonl').write_text('\n'.join(json.dumps({'seq':x['seq'],'mono_ns':x['mono_ns'],'len':x['len'],'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen'],'data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False) for x in ble_late_raw)+('\n' if ble_late_raw else ''),encoding='utf-8')
            (rd/'late_between_rounds_mqtt.jsonl').write_text('\n'.join(json.dumps({'seq':m['seq'],'mono_ns':m['mono_ns'],'conn_gen':m['conn_gen'],'topic_role':topic_role(m['topic']),'len':m['len'],'data_b64':base64.b64encode(m['data']).decode()},ensure_ascii=False) for m in mq_late_all)+('\n' if mq_late_all else ''),encoding='utf-8')
            (rd/'late_between_rounds_uart.bin').write_bytes(u_late)
            rec={'event':'late_between_rounds_failure','previous_trial':prev['r'],'ble_len':len(ble_late_buf),'ble_raw_count':len(ble_late_raw),'mqtt_count':len(mq_late_all),'mqtt_up_count':len(mq_late_up),'mqtt_retained_count':len(mq_late_ret),'mqtt_other_count':len(mq_late_oth),'uart_len':len(u_late),'uart_sha256':sha256(u_late),'raw_dir':str(rd),'uart_capture_errors':cap.errors_copy()}
            EV.add(**rec); EVCTL.add(event='late_between_rounds_failure',record=rec); failed=rec; return rec
        results=[]; ok_rounds=0
        for tr in range(TRIALS):
            if failed: break
            lt=await check_late()
            if lt: break
            pressure=make_payload(3072,f'R11|B|CR03|PRESS|T{tr}|',seed=f'r11bcr03p-{tr}')
            umarker=make_payload(256,f'R11|B|CR03|U2B|T{tr}|',seed=f'r11bcr03u-{tr}')
            bmarker=make_payload(128,f'R11|B|CR03|B2U|T{tr}|',seed=f'r11bcr03b-{tr}')
            exp_ble=pressure+umarker
            ble_start=len(c.raw_notifs); mq_start=len(pc.snapshot()); mq_conn_gen_start=pc.conn_gen; u_start=cap.total_len()
            ble_conn_gen_start=c.conn_gen; ble_sub_gen_start=c.subscription_generation
            if len(c.data_buf)!=0: raise RuntimeError('BLE data_buf not empty at trial start')
            capture_ready={'t':time.monotonic_ns(),'ble_connected':c.cli.is_connected,'mqtt_connected':pc.connected.is_set(),'mqtt_conn_gen':pc.conn_gen,'ble_conn_gen':c.conn_gen,'ble_sub_gen':c.subscription_generation,'uart_capture_errors':cap.errors_copy()}
            t_start=time.monotonic_ns()
            pressure_task=asyncio.create_task(asyncio.to_thread(measured_uart_write,uart,pressure))
            await asyncio.sleep(0.1)
            bwrite=None; berr=None
            try: bwrite=await measured_ble_write(c,bmarker,64)
            except Exception as e: berr=f'{type(e).__name__}: {e}'; bwrite={'type':'ble','input_len':len(bmarker),'return_len':0,'actual_write_len':0}
            t_after_ble_marker=time.monotonic_ns()
            try: pwrite=await pressure_task
            except Exception as e: pwrite={'type':'uart','input_len':len(pressure),'return_len':0,'actual_write_len':0,'error':f'{type(e).__name__}: {e}'}
            # wait for UART reverse marker via persistent reader, does not read serial directly
            u_wait_start=time.monotonic_ns(); b2u_reached=False
            while time.monotonic_ns()-u_wait_start < 3_000_000_000:
                u_now,_=cap.total_len(),0
                u_bytes,_=cap.slice_from(u_start)
                if len(u_bytes)>=EXPECT_UART: b2u_reached=True; break
                await asyncio.sleep(0.001)
            t_before_umarker=time.monotonic_ns()
            try: uw=await asyncio.to_thread(measured_uart_write,uart,umarker)
            except Exception as e: uw={'type':'uart','input_len':len(umarker),'return_len':0,'actual_write_len':0,'error':f'{type(e).__name__}: {e}'}
            # wait all targets or 25s total
            deadline=t_start+25_000_000_000; all_reached=False; timed_out=False
            while time.monotonic_ns()<deadline:
                u_b,_=cap.slice_from(u_start)
                ble_now=c.raw_notifs[ble_start:]
                ble_len_now=sum(x['len'] for x in ble_now)
                mq_all_now=pc.snapshot(); up_now,_,_=filter_mq(mq_all_now,mq_start,mq_conn_gen_start)
                mq_len_now=sum(m['len'] for m in up_now)
                if len(u_b)>=EXPECT_UART and ble_len_now>=EXPECT_BLE and mq_len_now>=EXPECT_MQTT:
                    all_reached=True; break
                await asyncio.sleep(0.001)
            if not all_reached: timed_out=True
            # compute reach times from raw captured records so far to set monitor end
            u_cur,_=cap.slice_from(u_start); u_cur_segs=cap.slice_segs(u_start,cap.total_len())
            t_u_cur,_=first_cross_ns(u_cur_segs,EXPECT_UART)
            ble_cur=list(c.raw_notifs[ble_start:]); t_b_cur,_=first_cross_ns(ble_cur,EXPECT_BLE)
            mq_cur_all=pc.snapshot(); mq_cur_up,_,_=filter_mq(mq_cur_all,mq_start,mq_conn_gen_start); t_m_cur,_=first_cross_ns(mq_cur_up,EXPECT_MQTT)
            if all_reached and t_u_cur is not None and t_b_cur is not None and t_m_cur is not None:
                monitor_end=max(t_u_cur,t_b_cur,t_m_cur)+1_000_000_000
            else:
                monitor_end=deadline+1_000_000_000
            if time.monotonic_ns()<monitor_end: await asyncio.sleep((monitor_end-time.monotonic_ns())/1e9)
            end_ns=time.monotonic_ns()
            u_round_bytes,u_end_total=cap.slice_from(u_start); u_segs=cap.slice_segs(u_start,u_end_total)
            ble_buf=c.take_data(); ble_end=len(c.raw_notifs)
            mq_all_end=pc.snapshot(); mq_end=len(mq_all_end)
            ble_raw_round=list(c.raw_notifs[ble_start:ble_end])
            ble_cb=b''.join(x['data'] for x in ble_raw_round)
            ble_cb_vs_buf=analyze_pair(ble_cb,ble_buf)
            mq_up_all,mq_ret_all,mq_oth_all=filter_mq(mq_all_end,mq_start,mq_conn_gen_start)
            mq_ret_round=[m for m in mq_ret_all if m['seq']<mq_end]
            mq_oth_round=[m for m in mq_oth_all if m['seq']<mq_end]
            mq_round_all=list(mq_all_end[mq_start:mq_end])
            mq_got=b''.join(m['data'] for m in mq_up_all)
            # reach timestamps from complete raw records
            t_uart_ns,uart_cum=first_cross_ns(u_segs,EXPECT_UART)
            t_ble_ns,ble_cum=first_cross_ns(ble_raw_round,EXPECT_BLE)
            t_mqtt_ns,mq_cum=first_cross_ns(mq_up_all,EXPECT_MQTT)
            timing_ok=bool(t_uart_ns is not None and t_ble_ns is not None and t_mqtt_ns is not None)
            delta_ns=(t_mqtt_ns-max(t_uart_ns,t_ble_ns)) if timing_ok else None
            uart_vs_marker=analyze_pair(bmarker,u_round_bytes); ble_vs_exp=analyze_pair(exp_ble,ble_got:=ble_cb); mq_vs_exp=analyze_pair(exp_ble,mq_got)
            unexpected_ble_gen=any(x['conn_gen']!=ble_conn_gen_start or x['sub_gen']!=ble_sub_gen_start for x in ble_raw_round)
            cap_errs=cap.errors_copy()
            bytes_ok=bool(pwrite.get('return_len')==3072 and pwrite.get('actual_write_len')==3072 and uw.get('return_len')==256 and uw.get('actual_write_len')==256 and bwrite.get('return_len')==128 and bwrite.get('actual_write_len')==128 and berr is None and uart_vs_marker['length_equal'] and uart_vs_marker['first_diff'] is None and ble_vs_exp['length_equal'] and ble_vs_exp['first_diff'] is None and mq_vs_exp['length_equal'] and mq_vs_exp['first_diff'] is None and not unexpected_ble_gen and len(mq_ret_round)==0 and len(mq_oth_round)==0 and len(cap_errs)==0 and ble_cb_vs_buf['length_equal'] and ble_cb_vs_buf['first_diff'] is None)
            ok=bool(bytes_ok and timing_ok and not timed_out)
            rd=RAW/f'trial{tr}'; rd.mkdir(parents=True,exist_ok=True)
            (rd/'pressure.bin').write_bytes(pressure); (rd/'umarker.bin').write_bytes(umarker); (rd/'bmarker.bin').write_bytes(bmarker)
            (rd/'uart_received.bin').write_bytes(u_round_bytes); (rd/'ble_received.bin').write_bytes(ble_cb); (rd/'ble_buffer.bin').write_bytes(ble_buf); (rd/'mqtt_received.bin').write_bytes(mq_got)
            ul=[]
            cum=0
            for i,s in enumerate(u_segs):
                cum+=s['len']
                ul.append({'uint_index':i,'mono_ns':s['mono_ns'],'rel_ns':s['mono_ns']-t_start,'global_off':s['off'],'slice_off':s['slice_off'],'len':s['len'],'cumulative':cum,'sha256':hashlib.sha256(s['data']).hexdigest(),'data_b64':base64.b64encode(s['data']).decode()})
            (rd/'uart_read_segments.jsonl').write_text('\n'.join(json.dumps(x,ensure_ascii=False) for x in ul)+('\n' if ul else ''),encoding='utf-8')
            bl=[]; cum=0
            for i,x in enumerate(ble_raw_round):
                cum+=x['len']
                bl.append({'round_notif_index':i,'global_seq':x['seq'],'mono_ns':x['mono_ns'],'rel_ns':x['mono_ns']-t_start,'len':x['len'],'cumulative':cum,'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen'],'sha256':hashlib.sha256(x['data']).hexdigest(),'data_b64':base64.b64encode(x['data']).decode()})
            (rd/'ble_notifications.jsonl').write_text('\n'.join(json.dumps(x,ensure_ascii=False) for x in bl)+('\n' if bl else ''),encoding='utf-8')
            ml=[]; cum=0
            for i,m in enumerate(mq_round_all):
                role=topic_role(m['topic']); is_up=bool(m['topic']==UP_TOPIC and not m['retain'] and m['conn_gen']==mq_conn_gen_start)
                if is_up: cum+=m['len']
                ml.append({'round_msg_index':i,'global_seq':m['seq'],'mono_ns':m['mono_ns'],'rel_ns':m['mono_ns']-t_start,'conn_gen':m['conn_gen'],'topic_role':role,'qos':m['qos'],'mid':m['mid'],'dup':m['dup'],'retain':m['retain'],'len':m['len'],'cumulative':(cum if is_up else None),'sha256':hashlib.sha256(m['data']).hexdigest(),'data_b64':base64.b64encode(m['data']).decode()})
            (rd/'mqtt_messages.jsonl').write_text('\n'.join(json.dumps(x,ensure_ascii=False) for x in ml)+('\n' if ml else ''),encoding='utf-8')
            rec={'event':'cr03_trial','trial':tr,'ok':ok,'bytes_ok':bytes_ok,'timing_ok':timing_ok,'timed_out':timed_out,'all_reached':all_reached,
                 'route':[6,1,0],'t_start_ns':t_start,'end_ns':end_ns,'capture_ready':capture_ready,
                 't_uart_ns':t_uart_ns,'t_ble_ns':t_ble_ns,'t_mqtt_ns':t_mqtt_ns,'t_uart_rel_ns':(t_uart_ns-t_start if t_uart_ns is not None else None),'t_ble_rel_ns':(t_ble_ns-t_start if t_ble_ns is not None else None),'t_mqtt_rel_ns':(t_mqtt_ns-t_start if t_mqtt_ns is not None else None),'delta_ns':delta_ns,
                 'timing_order':('incomplete' if delta_ns is None else ('mqtt_after_both_local' if delta_ns>0 else ('mqtt_before_later_local' if delta_ns<0 else 'equal_or_indistinguishable'))),
                 'write_pressure':pwrite,'write_bmarker':bwrite,'write_bmarker_error':berr,'write_umarker':uw,'t_ble_marker_send_rel_ns':t_after_ble_marker-t_start,'b2u_marker_wait_reached':b2u_reached,'t_before_umarker_rel_ns':t_before_umarker-t_start,
                 'pressure_len':len(pressure),'pressure_sha256':sha256(pressure),'umarker_len':len(umarker),'umarker_sha256':sha256(umarker),'bmarker_len':len(bmarker),'bmarker_sha256':sha256(bmarker),'expected_stream_len':len(exp_ble),'expected_stream_sha256':sha256(exp_ble),
                 'uart_received_len':len(u_round_bytes),'uart_received_sha256':sha256(u_round_bytes),'uart_vs_bmarker':uart_vs_marker,'ble_received_len':len(ble_cb),'ble_received_sha256':sha256(ble_cb),'ble_vs_expected':ble_vs_exp,'ble_buffer_sha256':sha256(ble_buf),'ble_callback_vs_buffer':ble_cb_vs_buf,
                 'ble_notification_count':len(ble_raw_round),'ble_notifications':[{'seq':x['seq'],'rel_ns':x['mono_ns']-t_start,'len':x['len'],'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen'],'sha16':sha256(x['data'])[:16]} for x in ble_raw_round],
                 'mqtt_received_len':len(mq_got),'mqtt_received_sha256':sha256(mq_got),'mqtt_vs_expected':mq_vs_exp,'mqtt_msg_count':len(mq_up_all),'mqtt_retained_round':[{'seq':m['seq'],'len':m['len'],'sha256':sha256(m['data'])} for m in mq_ret_round],'mqtt_other_round_count':len(mq_oth_round),
                 'mqtt_messages':[{'seq':m['seq'],'rel_ns':m['mono_ns']-t_start,'len':m['len'],'topic_role':topic_role(m['topic']),'qos':m['qos'],'mid':m['mid'],'dup':m['dup'],'retain':m['retain'],'conn_gen':m['conn_gen'],'sha16':sha256(m['data'])[:16]} for m in mq_round_all],
                 'uart_segment_count':len(u_segs),'uart_read_segments':[{'global_off':s['off'],'slice_off':s['slice_off'],'len':s['len'],'rel_ns':s['mono_ns']-t_start,'sha16':sha256(s['data'])[:16]} for s in u_segs],
                 'unexpected_ble_gen':unexpected_ble_gen,'uart_capture_errors':cap_errs,'ble_connected':c.cli.is_connected,'mqtt_connected':pc.connected.is_set(),'raw_dir':str(rd)}
            (rd/'round_record.json').write_text(json.dumps(rec,ensure_ascii=False,indent=1),encoding='utf-8')
            EV.add(**rec); results.append(rec)
            print('B11',tr,'ok',ok,'bytes',bytes_ok,'timing',timing_ok,'U',len(u_round_bytes),'B',len(ble_cb),'M',len(mq_got),'tU',rec['t_uart_rel_ns'],'tB',rec['t_ble_rel_ns'],'tM',rec['t_mqtt_rel_ns'],'delta_ns',delta_ns,'order',rec['timing_order'],flush=True)
            if not ok:
                failed=rec; EV.add(event='first_failure',trial=tr,record=rec); break
            prev={'label':'trial','r':tr,'ble_end':ble_end,'mq_end':mq_end,'u_end':u_end_total,'rd':rd}
            ok_rounds+=1
        if failed is None: await check_late()
        # post device stats: fresh after device uptime at end
        stats_post=None; delta=None; stats_ok=False; stats_checks=None
        try:
            end_up=await status_up(c)
            stats_post=await wait_pipe_state(end_up,45)
            txt=serial_since(0); pipes,bless,pubs=parse_stats(txt)
            if stats_post is not None:
                pf=[x for x in pubs if x['dev_ms'] is not None and x['dev_ms']>end_up]
                if pf: stats_post['puback']=pf[-1]
            delta=stats_delta(stats_pre,stats_post)
            if stats_post and failed is None and ok_rounds==TRIALS: stats_ok,stats_checks=check_stats(delta)
            else: stats_checks={'skipped_or_failed':True}
        except Exception as e:
            EVCTL.add(event='stats_post_error',error=f'{type(e).__name__}: {e}')
        EVCTL.add(event='stats_post',pre=stats_pre,post=stats_post,delta=delta,expected=expected_stats(),checks=stats_checks,stats_ok=stats_ok,rounds_ok=ok_rounds,failed=failed is not None)
        if failed is None: await check_late()
        if failed is None and ok_rounds==TRIALS and not stats_ok:
            failed={'event':'stats_anomaly','stats_checks':stats_checks,'delta':delta}; EV.add(**failed)
        overall=bool(failed is None and ok_rounds==TRIALS and stats_ok)
        EVCTL.add(event='summary',phase='B_cr03_timing_round11',overall_ok=overall,trials_ok=ok_rounds,trials_total=TRIALS,failed=failed is not None,stats_ok=stats_ok,
                  host_coverage_note='Real SDK internal lock stall cannot be deterministically forced in authorized environment; DP-07B Host fault-injection PASS covers exact sender task pause; this device stage verifies local BLE<->UART progress while MQTT uplink pressure drains and records independent host receive timestamps.',independent_wire_observation='NOT_AVAILABLE (no passive GPIO/HCI capture)')
        print('SUMMARY',json.dumps({'overall_ok':overall,'trials_ok':ok_rounds,'stats_ok':stats_ok,'failed':failed is not None},ensure_ascii=False),flush=True)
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
        await restore()
        if pc is not None:
            try: pc.close()
            except Exception: pass
        if c is not None:
            try: await c.close()
            except Exception: pass
ok=asyncio.run(main()); sys.exit(0 if ok else 2)
