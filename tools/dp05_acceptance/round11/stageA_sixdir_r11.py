import asyncio, sys, json, time, hashlib, base64, re, os, threading, urllib.request, traceback
from pathlib import Path
from bleak import BleakClient
sys.path.insert(0, '/tmp/dp07c-r11-20261220')
from dp07a_lib import *

EV=Evidence('/tmp/dp07c-r11-20261220/evidence/stageA_rounds_r11.jsonl', reset=True)
EVCTL=Evidence('/tmp/dp07c-r11-20261220/evidence/stageA_control_r11.jsonl', reset=True)
RAW=Path('/tmp/dp07c-r11-20261220/evidence/stageA_raw'); RAW.mkdir(parents=True, exist_ok=True)
EXPECT0='7679dcea93e699266158f921b364a138b4efabfa6bbb84196aea2b514401c39e'
EXPECT1='cb6a74711b61c445b2ce97ed1260947da4689050636ec193c4e8e93ef4dea7a4'
DIRS=[('u2b','UART1','BLE',(2,0,0)),('b2u','BLE','UART1',(0,1,0)),('u2m','UART1','MQTT',(4,0,0)),('m2u','MQTT','UART1',(0,0,1)),('b2m','BLE','MQTT',(0,4,0)),('m2b','MQTT','BLE',(0,0,2))]

def redact_macs(s):
    return re.sub(r'(?i)(?<![0-9a-f])([0-9a-f]{2}:){5}[0-9a-f]{2}(?![0-9a-f])','<mac>',s)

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

async def measured_ble_write(c,data,chunk):
    t0=time.monotonic_ns(); written=0; chunks=[]
    for i in range(0,len(data),chunk):
        d=data[i:i+chunk]
        await c.cli.write_gatt_char(DATA_RX,d,response=True)
        written+=len(d); chunks.append(len(d))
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
        if str(p) in pre.get('pipe',{}) and str(p) in post.get('pipe',{}):
            d[str(p)]={k:post['pipe'][str(p)][k]-pre['pipe'][str(p)][k] for k in ('rx','peak','overrun','tx','drop','busy_timeout')}
            d[str(p)]['raw']=post['pipe'][str(p)]
        elif p in pre.get('pipe',{}) and p in post.get('pipe',{}):
            d[str(p)]={k:post['pipe'][p][k]-pre['pipe'][p][k] for k in ('rx','peak','overrun','tx','drop','busy_timeout')}
            d[str(p)]['raw']=post['pipe'][p]
    if pre.get('puback') and post.get('puback'):
        d['puback']={'dp_enq_bytes':post['puback']['dp_enq_bytes']-pre['puback']['dp_enq_bytes'],'dp_fail_bytes':post['puback']['dp_fail_bytes']-pre['puback']['dp_fail_bytes'],'raw':post['puback']}
    elif post.get('puback'):
        d['puback']={'dp_enq_bytes':post['puback']['dp_enq_bytes'],'dp_fail_bytes':post['puback']['dp_fail_bytes'],'raw':post['puback'],'pre_missing':True}
    return d

def expected_stats():
    return {'0':{'rx':8192,'tx':8192},'1':{'rx':8192,'tx':8192},'2':{'rx':8192,'tx':8192},'puback':{'dp_enq_bytes':8192,'dp_fail_bytes':0}}

def check_stats(delta):
    exp=expected_stats()
    if not delta: return False,{'error':'delta None'}
    checks={}
    for p in ('0','1','2'):
        d=delta.get(p) or {}
        checks[p]=bool(d.get('rx')==exp[p]['rx'] and d.get('tx')==exp[p]['tx'] and d.get('overrun')==0 and d.get('drop')==0 and d.get('busy_timeout')==0)
    pa=delta.get('puback') or {}
    checks['puback']=bool(pa.get('dp_enq_bytes')==8192 and pa.get('dp_fail_bytes')==0)
    return all(checks.values()), checks

async def tb_credentials_precheck():
    uuid=env('IOTHUB_TB_DEVICE_UUID',required=True)
    st,obj=tb_request('GET',f'/api/device/{uuid}/credentials')
    tok=env('IOTHUB_TB_TOKEN',required=True)
    cid=obj.get('credentialsId') if isinstance(obj,dict) else None
    ok=bool(st==200 and isinstance(obj,dict) and cid==tok and obj.get('credentialsType')=='ACCESS_TOKEN')
    return {'event':'tb_credentials_precheck','http_status':st,'credentials_type':(obj.get('credentialsType') if isinstance(obj,dict) else None),'id_matches_local_env':bool(cid==tok),'id_len':len(str(cid or '')),'ok':ok}

async def main():
    c=None; pc=None; uart=None; cap=None; failed=None
    stop_cap_needed=False
    async def restore(fail):
        nonlocal c
        try:
            if c is None or not c.cli.is_connected:
                try:
                    if c is not None: await c.close()
                except Exception: pass
                c=await open_session()
            cfg=await c.v1('config.get',{'domains':['datapipe']},timeout=15); dp=(cfg.get('data') or {}).get('datapipe') or {}
            saved=dp.get('saved') or {}
            if not all(saved.get(k)==v for k,v in {'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}.items()):
                r=await c.v1('config.set',{'patch':{'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}},timeout=20)
                EVCTL.add(event='restore_routes',response=mask(r),ok=bool(r.get('ok')))
            cfgv=await c.v1('config.get',{'domains':['datapipe']},timeout=15); dpv=(cfgv.get('data') or {}).get('datapipe') or {}
            EVCTL.add(event='restore_routes_readback',datapipe=dpv,ok=bool((dpv.get('saved') or {}).get('data_route_uart1')==2 and (dpv.get('saved') or {}).get('data_route_ble')==5 and (dpv.get('saved') or {}).get('data_route_mqtt')==2 and dpv.get('effective')==dpv.get('saved') and dpv.get('loopback') is False))
            if fail:
                cfgm=await c.v1('config.get',{'domains':['mqtt']},timeout=15); mq=(cfgm.get('data') or {}).get('mqtt') or {}
                if not (mq.get('mqtt_backend')=='tb_selfhost' and mq.get('mqtt_port')==21883 and mq.get('mqtt_token_set') is True and mq.get('connected') is True):
                    rt=await restore_tb(c); EVCTL.add(event='restore_tb',**rt)
                cfgm2=await c.v1('config.get',{'domains':['mqtt']},timeout=15); mq2=(cfgm2.get('data') or {}).get('mqtt') or {}
                stm=await c.v1('device.status',{},timeout=15); md=((stm.get('data') or {}).get('mqtt') or {})
                EVCTL.add(event='restore_tb_readback',mqtt=mask_net(mq2),status_mqtt=md,ok=bool(mq2.get('mqtt_backend')=='tb_selfhost' and mq2.get('mqtt_port')==21883 and mq2.get('mqtt_token_set') is True and md.get('connected') is True))
            EVCTL.add(event='restore_done',failed=bool(fail))
        except Exception as e:
            EVCTL.add(event='restore_error',failed=bool(fail),error=f'{type(e).__name__}: {e}')
    try:
        serial_mark=serial_size()
        addr=env('IOTHUB_BLE_ADDR',required=True); cli=BleakClient(addr,timeout=15); await cli.connect()
        c=DiagBleClient(cli,addr); c.conn_gen=1
        await cli.start_notify(CMD_TX,c._on_cmd); await cli.start_notify(DATA_TX,c._on_data); await asyncio.sleep(0.15); await c.login()
        await check_identity(c,EVCTL)
        st=await c.v1('device.status',{},timeout=15); sd=st.get('data') or {}; ble_runtime=sd.get('ble') or {}
        seg=serial_since(serial_mark); policy=[redact_macs(l) for l in seg.splitlines() if 'conn params policy' in l or 'central connected' in l or 'data TX subscribe' in l]
        EVCTL.add(event='ble_connection',ble_mtu=ble_runtime.get('mtu'),ble_connected=ble_runtime.get('connected'),uptime_ms=sd.get('uptime_ms'),reset_reason=sd.get('reset_reason'),subscription_generation=c.subscription_generation,conn_gen=c.conn_gen,policy_lines=policy)
        tbc=await tb_credentials_precheck(); EVCTL.add(**tbc)
        if not tbc['ok']: raise RuntimeError('TB credential recovery precheck failed')
        pc=DiagMqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='r11a')
        pc.connect(8); suback=pc.subscribe(UP_TOPIC,1,5); await asyncio.sleep(0.4)
        pre_msgs=pc.snapshot(); retained=[m for m in pre_msgs if m['retain']]; pre_non=[m for m in pre_msgs if not m['retain']]
        EVCTL.add(event='mqtt_preflight',suback=suback,conn_gen=pc.conn_gen,retained_count=len(retained),retained=[{'seq':m['seq'],'len':m['len'],'sha256':sha256(m['data']),'qos':m['qos'],'mid':m['mid'],'dup':m['dup'],'retain':m['retain'],'data_b64':base64.b64encode(m['data']).decode()} for m in retained],pre_test_msg_count=len(pre_msgs),pre_nonretained_count=len(pre_non),pre_nonretained=[{'seq':m['seq'],'len':m['len'],'sha256':sha256(m['data'])} for m in pre_non])
        if len(retained)!=0 or len(pre_non)!=0:
            raise RuntimeError(f'custom MQTT residual before switch: retained={len(retained)} nonretained={len(pre_non)}')
        for r,tag,seed,esh in [(0,'R10|A|u2b|R0|','r10a-u2b-0',EXPECT0),(1,'R10|A|u2b|R1|','r10a-u2b-1',EXPECT1)]:
            if sha256(make_payload(4096,tag,seed=seed))!=esh: raise RuntimeError('fixed payload hash mismatch')
        sw=await ensure_custom(c); EVCTL.add(event='custom_backend',**sw)
        uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
        if int(uart.ser.baudrate)!=115200 or uart.ser.bytesize!=8 or uart.ser.parity!='N' or uart.ser.stopbits!=1: raise RuntimeError('host UART config mismatch')
        await asyncio.to_thread(uart.flush_input)
        cap=UartCapture(uart); cap.start(); stop_cap_needed=True
        await asyncio.sleep(0.3)
        c.clear_data(); pre_ble=c.take_data(); pre_ble_raw_start=len(c.raw_notifs)
        pre_mq_all=pc.snapshot(); pre_mq_up,pre_mq_ret,pre_mq_other=filter_mq(pre_mq_all,0,pc.conn_gen)
        pre_u,pre_u_total=cap.slice_from(0)
        EVCTL.add(event='pre_test_drain',ble_len=len(pre_ble),ble_sha256=sha256(pre_ble),ble_raw_count=pre_ble_raw_start,mq_total_count=len(pre_mq_all),mq_up_count=len(pre_mq_up),mq_up_len=sum(m['len'] for m in pre_mq_up),mq_retained_count=len(pre_mq_ret),mq_other_count=len(pre_mq_other),uart_len=len(pre_u),uart_sha256=sha256(pre_u),uart_capture_errors=cap.errors_copy())
        if len(pre_ble)!=0 or len(pre_mq_up)!=0 or len(pre_mq_ret)!=0 or len(pre_u)!=0:
            raise RuntimeError(f'pre-test residual: ble={len(pre_ble)} mq_up={len(pre_mq_up)} mq_ret={len(pre_mq_ret)} uart={len(pre_u)}')
        stats_pre=await wait_pipe_state(0,45)
        EVCTL.add(event='stats_pre',snapshot=stats_pre,available=stats_pre is not None)
        pre_rd=RAW/'pre_test_drain'; pre_rd.mkdir(parents=True,exist_ok=True)
        results=[]; ok_count=0
        prev={'label':'pre_test_drain','r':None,'ble_end':pre_ble_raw_start,'mq_end':len(pre_mq_all),'u_end':pre_u_total,'rd':pre_rd}
        async def check_late():
            nonlocal failed, prev
            if prev is None: return None
            await asyncio.sleep(0.05)
            ble_late_raw=c.raw_notifs[prev['ble_end']:]
            ble_late_buf=c.take_data()
            mq_all=pc.snapshot(); mq_late_all=mq_all[prev['mq_end']:]
            mq_late_up, mq_late_ret, mq_late_other=filter_mq(mq_all,prev['mq_end'],pc.conn_gen)
            u_late,u_now=cap.slice_from(prev['u_end'])
            if len(ble_late_buf)==0 and len(ble_late_raw)==0 and len(mq_late_all)==0 and len(u_late)==0:
                return None
            rd=prev['rd']; ev=[]
            (rd/'late_between_rounds_ble.bin').write_bytes(ble_late_buf)
            ev.append({'event':'late_between_rounds_ble','count':len(ble_late_raw),'concat_len':len(ble_late_buf),'sha256':sha256(ble_late_buf),'notifications':[{'seq':x['seq'],'mono_ns':x['mono_ns'],'len':x['len'],'data_b64':base64.b64encode(x['data']).decode(),'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen']} for x in ble_late_raw]})
            (rd/'late_between_rounds_mqtt.jsonl').write_text('\n'.join(json.dumps({'seq':m['seq'],'mono_ns':m['mono_ns'],'conn_gen':m['conn_gen'],'topic_role':topic_role(m['topic']),'len':m['len'],'data_b64':base64.b64encode(m['data']).decode()},ensure_ascii=False) for m in mq_late_all)+('\n' if mq_late_all else ''),encoding='utf-8')
            (rd/'late_between_rounds_mqtt_concat.bin').write_bytes(b''.join(m['data'] for m in mq_late_up))
            (rd/'late_between_rounds_uart.bin').write_bytes(u_late)
            rec={'event':'late_between_rounds_failure','previous_direction':prev['label'],'previous_round':prev['r'],'ble_len':len(ble_late_buf),'ble_raw_count':len(ble_late_raw),'mqtt_count':len(mq_late_all),'mqtt_up_count':len(mq_late_up),'mqtt_retained_count':len(mq_late_ret),'mqtt_other_count':len(mq_late_other),'uart_len':len(u_late),'uart_sha256':sha256(u_late),'raw_dir':str(rd),'uart_capture_errors':cap.errors_copy()}
            EV.add(**rec); EVCTL.add(event='late_between_rounds_failure',record=rec)
            failed=rec
            return rec
        for label,src,dst,route in DIRS:
            if failed: break
            lt=await check_late()
            if lt: break
            try:
                await set_routes_ble(c,*route,f'R11_A_{label}',EVCTL); await asyncio.sleep(0.2)
                stt=await c.v1('device.status',{},timeout=10); mtu=((stt.get('data') or {}).get('ble') or {}).get('mtu') or 256; bchunk=max(20,min(240,mtu-3))
            except Exception as e:
                failed={'event':'setup_failure','direction':label,'error':f'{type(e).__name__}: {e}'}; EV.add(**failed); break
            for r in range(3):
                if failed: break
                # check late data from previous round before any new send or clear
                lt=await check_late()
                if lt: break
                if label=='u2b' and r==0: tag='R10|A|u2b|R0|'; seed='r10a-u2b-0'; exp=EXPECT0
                elif label=='u2b' and r==1: tag='R10|A|u2b|R1|'; seed='r10a-u2b-1'; exp=EXPECT1
                else: tag=f'R10|A|{label}|R{r}|'; seed=f'r10a-{label}-{r}'; exp=None
                p=make_payload(4096,tag,seed=seed)
                if exp is not None and sha256(p)!=exp: raise RuntimeError('payload hash mismatch')
                # capture start before send; UART thread already running
                ble_raw_start=len(c.raw_notifs); mq_start=len(pc.snapshot()); mq_conn_gen_start=pc.conn_gen
                u_start=cap.total_len()
                ble_conn_gen_start=c.conn_gen; sub_gen_start=c.subscription_generation
                if len(c.data_buf)!=0: raise RuntimeError('BLE data_buf not empty at round start')
                t_start=time.monotonic_ns(); winfo={}; werr=None
                try:
                    if label in ('u2b','u2m'): winfo=await asyncio.to_thread(measured_uart_write,uart,p)
                    elif label in ('b2u','b2m'): winfo=await measured_ble_write(c,p,bchunk)
                    else:
                        w0=time.monotonic_ns(); mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5); w1=time.monotonic_ns()
                        winfo={'type':'mqtt_down','t_before_ns':w0,'t_after_write_ns':w1,'elapsed_ns':w1-w0,'input_len':len(p),'return_len':len(p),'actual_write_len':len(p),'publish_count':1,'mid':mid}
                except Exception as e:
                    werr=f'{type(e).__name__}: {e}'; winfo={'type':label,'input_len':len(p),'return_len':0,'actual_write_len':0}
                deadline=t_start+15_000_000_000; reached_ns=None; timeout=False
                while werr is None and time.monotonic_ns()<deadline:
                    if dst=='BLE':
                        if len(c.data_buf)>=4096: reached_ns=time.monotonic_ns(); break
                    elif dst=='MQTT':
                        mq_all_now=pc.snapshot(); up_now,_,_=filter_mq(mq_all_now,mq_start,mq_conn_gen_start)
                        if sum(m['len'] for m in up_now)>=4096: reached_ns=time.monotonic_ns(); break
                    else:
                        u_now,_=cap.slice_from(u_start)
                        if len(u_now)>=4096: reached_ns=time.monotonic_ns(); break
                    await asyncio.sleep(0.001)
                if werr is not None or reached_ns is None: timeout=True
                else:
                    end_mon=reached_ns+1_000_000_000
                    if time.monotonic_ns()<end_mon: await asyncio.sleep((end_mon-time.monotonic_ns())/1e9)
                take_ns=time.monotonic_ns()
                ble_got=c.take_data(); take_ble_raw=len(c.raw_notifs)
                take_mq_idx=len(pc.snapshot())
                u_got_tmp,u_take_total=cap.slice_from(u_start)  # bytes from u_start through take
                u_got=u_got_tmp
                u_take_segs=cap.slice_segs(u_start,u_take_total)
                pre_ok=bool(werr is None and not timeout and winfo.get('return_len')==4096 and winfo.get('actual_write_len')==4096 and c.cli.is_connected and pc.connected.is_set())
                await asyncio.sleep(0.2)
                ble_tail=c.take_data(); ble_raw_end=len(c.raw_notifs)
                mq_all_end=pc.snapshot(); mq_end=len(mq_all_end)
                u_round_bytes,u_end_total=cap.slice_from(u_start)
                u_round_segs=cap.slice_segs(u_start,u_end_total)
                u_tail=u_round_bytes[len(u_got):]
                # raw slices
                ble_raw_round=ble_raw_round=[]
                ble_raw_round=list(c.raw_notifs[ble_raw_start:ble_raw_end])
                ble_raw_got=list(c.raw_notifs[ble_raw_start:take_ble_raw])
                ble_cb=b''.join(x['data'] for x in ble_raw_got)
                ble_tail_concat=b''.join(x['data'] for x in c.raw_notifs[take_ble_raw:ble_raw_end])
                mq_round_all=list(mq_all_end[mq_start:mq_end])
                mq_up_all,ret_mq_all,other_mq_all=filter_mq(mq_all_end,mq_start,mq_conn_gen_start)
                mq_got_msgs=[m for m in mq_up_all if m['seq']<take_mq_idx]
                mq_tail_msgs=[m for m in mq_up_all if m['seq']>=take_mq_idx]
                mq_got=b''.join(m['data'] for m in mq_got_msgs)
                mq_tail=b''.join(m['data'] for m in mq_tail_msgs)
                mq_ret_round=[m for m in ret_mq_all if m['seq']<mq_end]
                mq_other_round=[m for m in other_mq_all if m['seq']<mq_end]
                # select target and unselected
                if dst=='BLE':
                    target_got=ble_got; cb_frame=ble_cb; cb_vs_target=analyze_pair(ble_cb,ble_got); target_tail=ble_tail; target_tail_concat=ble_tail_concat
                    unselected_uart=u_round_bytes; unselected_mqtt=b''.join(m['data'] for m in mq_up_all); unselected_ble=b''
                elif dst=='MQTT':
                    target_got=mq_got; cb_frame=mq_got; cb_vs_target=analyze_pair(mq_got,mq_got); target_tail=mq_tail; target_tail_concat=mq_tail
                    unselected_ble=ble_got+ble_tail; unselected_uart=u_round_bytes; unselected_mqtt=b''
                else:
                    target_got=u_got; cb_frame=u_got; cb_vs_target=analyze_pair(u_got,u_got); target_tail=u_tail; target_tail_concat=u_tail
                    unselected_ble=ble_got+ble_tail; unselected_mqtt=b''.join(m['data'] for m in mq_up_all); unselected_uart=b''
                app_an=analyze_pair(p,target_got)
                target_tail_ok=bool(len(target_tail)==0 and target_tail_concat==target_tail)
                unselected_ok=bool(len(unselected_uart)==0 and len(unselected_ble)==0 and len(unselected_mqtt)==0)
                cap_errs=cap.errors_copy()
                ok=bool(pre_ok and app_an['length_equal'] and app_an['first_diff'] is None and cb_vs_target['length_equal'] and cb_vs_target['first_diff'] is None and target_tail_ok and unselected_ok and len(mq_ret_round)==0 and len(mq_other_round)==0 and len(cap_errs)==0 and c.cli.is_connected and pc.connected.is_set() and pc.conn_gen==mq_conn_gen_start and c.subscription_generation==sub_gen_start)
                # save raw before next/restore
                rd=RAW/f'{label}_r{r}'; rd.mkdir(parents=True,exist_ok=True)
                (rd/'sent.bin').write_bytes(p)
                (rd/'unselected_uart.bin').write_bytes(unselected_uart); (rd/'unselected_ble.bin').write_bytes(unselected_ble); (rd/'unselected_mqtt.bin').write_bytes(unselected_mqtt)
                (rd/'target_got.bin').write_bytes(target_got); (rd/'target_tail.bin').write_bytes(target_tail)
                (rd/'ble_got.bin').write_bytes(ble_got); (rd/'ble_callback_concat.bin').write_bytes(ble_cb); (rd/'ble_tail.bin').write_bytes(ble_tail); (rd/'ble_tail_concat.bin').write_bytes(ble_tail_concat)
                (rd/'mqtt_got_concat.bin').write_bytes(mq_got); (rd/'mqtt_tail_concat.bin').write_bytes(mq_tail); (rd/'mqtt_total_concat.bin').write_bytes(mq_got+mq_tail)
                (rd/'uart_got.bin').write_bytes(u_got); (rd/'uart_tail.bin').write_bytes(u_tail); (rd/'uart_round.bin').write_bytes(u_round_bytes)
                bl_lines=[]
                for i,x in enumerate(ble_raw_round):
                    bl_lines.append(json.dumps({'round_notif_index':i,'global_seq':x['seq'],'mono_ns':x['mono_ns'],'rel_ns':x['mono_ns']-t_start,'len':x['len'],'sha256':hashlib.sha256(x['data']).hexdigest(),'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen'],'window':'got' if x['seq']<take_ble_raw else 'tail','data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False))
                (rd/'ble_notifications.jsonl').write_text('\n'.join(bl_lines)+('\n' if bl_lines else ''),encoding='utf-8')
                mq_lines=[]
                for i,m in enumerate(mq_round_all):
                    if m['topic']==UP_TOPIC and not m['retain'] and m['conn_gen']==mq_conn_gen_start:
                        win='got' if m['seq']<take_mq_idx else 'tail'
                    else: win='other_or_retained'
                    mq_lines.append(json.dumps({'round_msg_index':i,'global_seq':m['seq'],'mono_ns':m['mono_ns'],'rel_ns':m['mono_ns']-t_start,'conn_gen':m['conn_gen'],'topic_role':topic_role(m['topic']),'qos':m['qos'],'mid':m['mid'],'dup':m['dup'],'retain':m['retain'],'len':m['len'],'sha256':hashlib.sha256(m['data']).hexdigest(),'window':win,'data_b64':base64.b64encode(m['data']).decode()},ensure_ascii=False))
                (rd/'mqtt_messages.jsonl').write_text('\n'.join(mq_lines)+('\n' if mq_lines else ''),encoding='utf-8')
                ul_lines=[]
                for i,s in enumerate(u_round_segs):
                    ul_lines.append(json.dumps({'uint_index':i,'mono_ns':s['mono_ns'],'rel_ns':s['mono_ns']-t_start,'global_off':s['off'],'slice_off':s['slice_off'],'len':s['len'],'sha256':hashlib.sha256(s['data']).hexdigest(),'window':'got' if (s['off']+s['slice_off']+s['len']<=u_start+len(u_got)) else 'tail','data_b64':base64.b64encode(s['data']).decode()},ensure_ascii=False))
                (rd/'uart_read_segments.jsonl').write_text('\n'.join(ul_lines)+('\n' if ul_lines else ''),encoding='utf-8')
                ble_meta=[{'round_notif_index':i,'global_seq':x['seq'],'len':x['len'],'rel_ns':x['mono_ns']-t_start,'sha16':sha256(x['data'])[:16],'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen'],'window':'got' if x['seq']<take_ble_raw else 'tail'} for i,x in enumerate(ble_raw_round)]
                mq_meta=[{'round_msg_index':i,'global_seq':m['seq'],'rel_ns':m['mono_ns']-t_start,'len':m['len'],'sha16':sha256(m['data'])[:16],'topic_role':topic_role(m['topic']),'qos':m['qos'],'mid':m['mid'],'dup':m['dup'],'retain':m['retain'],'conn_gen':m['conn_gen'],'window':('got' if (m['topic']==UP_TOPIC and not m['retain'] and m['conn_gen']==mq_conn_gen_start and m['seq']<take_mq_idx) else 'tail')} for i,m in enumerate(mq_round_all)]
                rec={'event':'round','direction':label,'src':src,'dst':dst,'round':r,'route':list(route),'mtu':mtu,'ble_write_chunk':bchunk,'ok':ok,
                     'sent_len':len(p),'sent_sha256':sha256(p),'expected_sha256':exp,'write':winfo,'write_error':werr,'t_start_ns':t_start,'reached_rel_ns':(reached_ns-t_start if reached_ns is not None else None),'take_rel_ns':take_ns-t_start,
                     'timeout':timeout,'pre_ok':pre_ok,'target_got_len':len(target_got),'target_got_sha256':sha256(target_got),'target_tail_len':len(target_tail),'target_tail_sha256':sha256(target_tail),'target_tail_concat_len':len(target_tail_concat),
                     'application_compare_frame':{'source':'ble_got' if dst=='BLE' else ('mqtt_got_concat' if dst=='MQTT' else 'uart_got'),'len':len(target_got),'sha256':sha256(target_got)},
                     'target_vs_sent':app_an,'callback_concat_len':len(cb_frame),'callback_concat_sha256':sha256(cb_frame),'callback_concat_vs_target':cb_vs_target,'target_tail_vs_concat':analyze_pair(target_tail_concat,target_tail),
                     'unselected_uart_len':len(unselected_uart),'unselected_ble_len':len(unselected_ble),'unselected_mqtt_len':len(unselected_mqtt),'unselected_ok':unselected_ok,
                     'ble_got_len':len(ble_got),'ble_callback_concat_len':len(ble_cb),'ble_tail_len':len(ble_tail),'ble_tail_concat_len':len(ble_tail_concat),
                     'mqtt_got_len':len(mq_got),'mqtt_tail_len':len(mq_tail),'mqtt_got_msg_count':len(mq_got_msgs),'mqtt_tail_msg_count':len(mq_tail_msgs),'mqtt_retained_round':[{'seq':m['seq'],'len':m['len'],'sha256':sha256(m['data'])} for m in mq_ret_round],'mqtt_other_round_count':len(mq_other_round),
                     'uart_got_len':len(u_got),'uart_tail_len':len(u_tail),'uart_round_len':len(u_round_bytes),'uart_segment_count':len(u_round_segs),'uart_capture_errors':cap_errs,
                     'ble_notification_count':len(ble_raw_round),'ble_notifications':ble_meta,'mqtt_messages':mq_meta,'uart_read_segments':[{'uint_index':i,'global_off':s['off'],'slice_off':s['slice_off'],'len':s['len'],'rel_ns':s['mono_ns']-t_start,'sha16':sha256(s['data'])[:16]} for i,s in enumerate(u_round_segs)],
                     'raw_dir':str(rd),'ble_connected':c.cli.is_connected,'mqtt_connected':pc.connected.is_set(),'ble_conn_gen':c.conn_gen,'ble_sub_gen':c.subscription_generation,'mqtt_conn_gen':pc.conn_gen}
                (rd/'round_record.json').write_text(json.dumps(rec,ensure_ascii=False,indent=1),encoding='utf-8')
                EV.add(**rec); results.append(rec)
                print('A11',label,'R',r,'ok',ok,'dst',dst,'target',len(target_got),'fd',app_an['first_diff'],'cb_fd',cb_vs_target['first_diff'],'tail',len(target_tail),'unsel',len(unselected_uart),len(unselected_ble),len(unselected_mqtt),'mqmsgs',len(mq_got_msgs),'uartsegs',len(u_round_segs),'write',winfo.get('return_len'),flush=True)
                if not ok:
                    failed=rec; EV.add(event='first_failure',direction=label,round=r,record=rec); break
                prev={'label':label,'r':r,'ble_end':ble_raw_end,'mq_end':mq_end,'u_end':u_end_total,'rd':rd}
                ok_count+=1
        # final late check after last round / before summary
        if failed is None:
            await check_late()
        stats_post=None; delta=None; stats_ok=False; stats_checks=None
        if stats_pre is not None and (ok_count>0 or failed is not None):
            min_dev=max(v['dev_ms'] for v in (stats_pre.get('pipe') or {}).values()) if stats_pre.get('pipe') else 0
            stats_post=await wait_pipe_state(min_dev,45)
            txt=serial_since(0); pipes,bless,pubs=parse_stats(txt)
            if stats_post is not None:
                if stats_post.get('puback') is None and pubs: stats_post['puback']=pubs[-1]
                elif pubs and stats_post.get('puback') and stats_post['puback'].get('dev_ms') is not None and pubs[-1]['dev_ms'] and pubs[-1]['dev_ms']>stats_post['puback']['dev_ms']: stats_post['puback']=pubs[-1]
            delta=stats_delta(stats_pre,stats_post)
            stats_ok,stats_checks=check_stats(delta) if stats_post and failed is None and ok_count==18 else (False,{'skipped_or_failed':True})
        EVCTL.add(event='stats_post',pre=stats_pre,post=stats_post,delta=delta,expected=expected_stats(),checks=stats_checks,stats_ok=stats_ok,rounds_ok=ok_count,failed=failed is not None)
        if failed is None:
            await check_late()
        if failed is None and ok_count==18 and not stats_ok:
            failed={'event':'stats_anomaly','stats_checks':stats_checks,'delta':delta}; EV.add(**failed)
        overall=bool(failed is None and ok_count==18 and stats_ok)
        EVCTL.add(event='summary',phase='A_sixdir_4096_round11',overall_ok=overall,rounds_ok=ok_count,total_target_bytes=ok_count*4096,failed=(failed is not None),failed_direction=(failed.get('direction') if failed else None),failed_round=(failed.get('round') if failed else None),stats_ok=stats_ok,independent_wire_observation='NOT_AVAILABLE (no passive GPIO/HCI capture)')
        print('SUMMARY',json.dumps({'overall_ok':overall,'rounds_ok':ok_count,'stats_ok':stats_ok,'failed':failed is not None},ensure_ascii=False),flush=True)
        return overall
    except Exception as e:
        failed={'event':'exception','error':f'{type(e).__name__}: {e}','traceback':traceback.format_exc()}; EVCTL.add(**failed); print('EXCEPTION',failed['error'],flush=True); traceback.print_exc(); return False
    finally:
        if cap is not None and stop_cap_needed:
            try: cap.stop()
            except Exception: pass
        if uart is not None:
            try: uart.close()
            except Exception: pass
        await restore(failed is not None)
        if pc is not None:
            try: pc.close()
            except Exception: pass
        if c is not None:
            try: await c.close()
            except Exception: pass
ok=asyncio.run(main()); sys.exit(0 if ok else 2)
