import asyncio, sys, json, time, hashlib, base64, re, os, threading, traceback, random
from pathlib import Path
from bleak import BleakClient
sys.path.insert(0, '/tmp/dp07c-r11-20261220')
from dp07a_lib import *

EV=Evidence('/tmp/dp07c-r11-20261220/evidence/stageC1_rounds_r11.jsonl', reset=True)
EVCTL=Evidence('/tmp/dp07c-r11-20261220/evidence/stageC1_control_r11.jsonl', reset=True)
RAW=Path('/tmp/dp07c-r11-20261220/evidence/stageC_raw'); RAW.mkdir(parents=True,exist_ok=True)

def redact_macs(s): return re.sub(r'(?i)(?<![0-9a-f])([0-9a-f]{2}:){5}[0-9a-f]{2}(?![0-9a-f])','<mac>',s)
def topic_role(topic):
    if topic==UP_TOPIC: return 'up'
    if topic==DOWN_TOPIC: return 'down'
    if topic==CUSTOM_RESP: return 'rpc_resp'
    if topic==CUSTOM_RPC: return 'rpc_req'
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
    ctx=None
    if first is not None and first<n:
        lo=max(0,first-16); hi=min(max(len(a),len(b)),first+16)
        ctx={'a_hex':a[lo:min(hi,len(a))].hex(),'b_hex':b[lo:min(hi,len(b))].hex(),'first_offset_in_window':first-lo}
    return {'a_len':len(a),'b_len':len(b),'length_equal':len(a)==len(b),'a_sha256':sha256(a),'b_sha256':sha256(b),'first_diff':first,'last_diff':last,'diff_byte_count':diff,'diff_intervals':iv,'common_prefix_len':lcp,'common_suffix_len':lcs,'first_diff_context16':ctx}
def prefix_info(data,p):
    return {'len':len(data),'sha256':sha256(data),'is_prefix':bool(len(data)<=len(p) and p.startswith(data)),'exact':bool(data==p),'first_diff':next((i for i,(x,y) in enumerate(zip(data,p)) if x!=y), (None if len(data)<=len(p) else len(p)))}
async def wait_serial_event(mark, substr, timeout=3.0):
    t0=time.monotonic_ns(); dl=t0+int(timeout*1e9)
    while time.monotonic_ns()<dl:
        txt=serial_since(mark)
        if substr in txt:
            lines=[redact_macs(l) for l in txt.splitlines() if substr in l]
            line=lines[-1] if lines else redact_macs(substr)
            m=re.match(r'[IWE] \((\d+)\)',line)
            return {'found':True,'substr':substr,'line':line,'device_ms':(int(m.group(1)) if m else None),'host_detect_rel_ns':time.monotonic_ns()-t0,'host_detect_ns':time.monotonic_ns()}
        await asyncio.sleep(0.005)
    return {'found':False,'substr':substr,'host_detect_rel_ns':time.monotonic_ns()-t0,'host_detect_ns':time.monotonic_ns()}

RPC_SEQ=0
async def rpc_call(pc,cmd,args=None,timeout=6.0):
    global RPC_SEQ; RPC_SEQ+=1
    rid=f'r11c-{int(time.time()*1000)}-{RPC_SEQ}'
    req={'id':rid,'version':'1.0','cmd':cmd,'args':args or {}}
    mark=len(pc.snapshot()); t0=time.monotonic_ns()
    mid=pc.publish(CUSTOM_RPC,json.dumps(req,separators=(',',':')),qos=1,timeout=5)
    dl=t0+int(timeout*1e9)
    while time.monotonic_ns()<dl:
        snap=pc.snapshot()
        for m in snap[mark:]:
            if m['topic']!=CUSTOM_RESP: continue
            try: obj=json.loads(m['data'].decode())
            except Exception: continue
            if str(obj.get('id'))==str(rid):
                rec={'request':req,'response_masked':mask(obj),'response_len':m['len'],'response_sha256':sha256(m['data']),'response_mono_ns':m['mono_ns'],'latency_ns':m['mono_ns']-t0,'mid':mid}
                return obj,rec
        await asyncio.sleep(0.004)
    raise TimeoutError(f'mqtt rpc timeout {cmd} id={rid}')

async def rpc_verify_route(pc,u,b,m,label,ev):
    want={'data_route_uart1':u,'data_route_ble':b,'data_route_mqtt':m}
    obj,rec=await rpc_call(pc,'config.set',{'patch':want})
    rec.update({'event':'route_rpc_set','label':label,'want':want,'ok':bool(obj.get('ok'))})
    ev.add(**rec)
    if not obj.get('ok'): raise RuntimeError(f'route rpc set failed {label}: {mask(obj)}')
    await asyncio.sleep(0.05)
    getobj,grec=await rpc_call(pc,'config.get',{'domains':['datapipe']})
    grec.update({'event':'route_rpc_readback','label':label}); ev.add(**grec)
    dp=(getobj.get('data') or {}).get('datapipe') or {}
    want_excl=bool((m&1) and not (b&1))
    ok=bool((dp.get('saved') or {})==want and (dp.get('effective') or {})==want and dp.get('loopback') is False and dp.get('mqtt_exclusive')==want_excl)
    ev.add(event='route_rpc_verify',label=label,want=want,datapipe=dp,ok=ok)
    if not ok: raise RuntimeError(f'route rpc verify failed {label}: {dp}')
    return dp

def save_serial_excerpt(rd,mark,name='serial_excerpt.log'):
    txt=serial_since(mark)
    lines=[redact_macs(l) for l in txt.splitlines()]
    (rd/name).write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
def phase_of(ns,cuts):
    # cuts list (name,start_ns,end_ns)
    for name,a,b in cuts:
        if (a is None or ns>=a) and (b is None or ns<b): return name
    return 'other'

def save_ble_phases(rd,c,start_idx,end_idx,t_start,cuts):
    notifs=list(c.raw_notifs[start_idx:end_idx])
    lines=[]; phase_bytes={}
    cum=0
    for i,x in enumerate(notifs):
        ph=phase_of(x['mono_ns'],cuts)
        phase_bytes.setdefault(ph,bytearray()).extend(x['data'])
        lines.append(json.dumps({'round_notif_index':i,'global_seq':x['seq'],'conn_gen':x['conn_gen'],'sub_gen':x['sub_gen'],'mono_ns':x['mono_ns'],'rel_ns':x['mono_ns']-t_start,'len':x['len'],'cumulative':cum+x['len'],'sha256':hashlib.sha256(x['data']).hexdigest(),'phase':ph,'data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False))
        cum+=x['len']
    (rd/'ble_notifications.jsonl').write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
    for ph,data in phase_bytes.items():
        (rd/f'ble_{ph}.bin').write_bytes(bytes(data))
    return {'all':notifs,'bytes':b''.join(x['data'] for x in notifs),'phases':{k:bytes(v) for k,v in phase_bytes.items()}}

def save_uart_phases(rd,cap,u_start,u_end,t_start,cuts):
    segs=cap.slice_segs(u_start,u_end)
    lines=[]; phase_bytes={}; cum=0; allb=bytearray()
    for i,s in enumerate(segs):
        ph=phase_of(s['mono_ns'],cuts)
        phase_bytes.setdefault(ph,bytearray()).extend(s['data'])
        allb.extend(s['data'])
        lines.append(json.dumps({'round_seg_index':i,'mono_ns':s['mono_ns'],'rel_ns':s['mono_ns']-t_start,'global_off':s['off'],'slice_off':s['slice_off'],'len':s['len'],'cumulative':cum+s['len'],'sha256':hashlib.sha256(s['data']).hexdigest(),'phase':ph,'data_b64':base64.b64encode(s['data']).decode()},ensure_ascii=False))
        cum+=s['len']
    (rd/'uart_read_segments.jsonl').write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
    for ph,data in phase_bytes.items():
        (rd/f'uart_{ph}.bin').write_bytes(bytes(data))
    return {'segs':segs,'bytes':bytes(allb),'phases':{k:bytes(v) for k,v in phase_bytes.items()}}

def save_ble_phases_list(rd,notifs,t_start,cuts):
    lines=[]; phase_bytes={}; cum=0
    for i,x in enumerate(notifs):
        ph=phase_of(x['mono_ns'],cuts)
        phase_bytes.setdefault(ph,bytearray()).extend(x['data'])
        lines.append(json.dumps({'round_notif_index':i,'global_seq':x['seq'],'conn_gen':x['conn_gen'],'sub_gen':x['sub_gen'],'mono_ns':x['mono_ns'],'rel_ns':x['mono_ns']-t_start,'len':x['len'],'cumulative':cum+x['len'],'sha256':hashlib.sha256(x['data']).hexdigest(),'phase':ph,'data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False))
        cum+=x['len']
    (rd/'ble_notifications.jsonl').write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
    for ph,data in phase_bytes.items():
        (rd/f'ble_{ph}.bin').write_bytes(bytes(data))
    return {'all':notifs,'bytes':b''.join(x['data'] for x in notifs),'phases':{k:bytes(v) for k,v in phase_bytes.items()}}

async def tb_credentials_precheck():
    uuid=env('IOTHUB_TB_DEVICE_UUID',required=True); st,obj=tb_request('GET',f'/api/device/{uuid}/credentials')
    tok=env('IOTHUB_TB_TOKEN',required=True); cid=obj.get('credentialsId') if isinstance(obj,dict) else None
    return {'event':'tb_credentials_precheck','http_status':st,'credentials_type':(obj.get('credentialsType') if isinstance(obj,dict) else None),'id_matches_local_env':bool(cid==tok),'id_len':len(str(cid or '')),'ok':bool(st==200 and isinstance(obj,dict) and cid==tok and obj.get('credentialsType')=='ACCESS_TOKEN')}

async def main():
    c=None; pc=None; uart=None; cap=None; failed=None; session_counter=0
    async def open_diag(label):
        nonlocal session_counter
        session_counter+=1; conn_gen=session_counter
        addr=env('IOTHUB_BLE_ADDR',required=True); cli=BleakClient(addr,timeout=15); await cli.connect()
        x=DiagBleClient(cli,addr); x.conn_gen=conn_gen
        await cli.start_notify(CMD_TX,x._on_cmd); await cli.start_notify(DATA_TX,x._on_data); await asyncio.sleep(0.15); await x.login()
        EVCTL.add(event='ble_session_open',label=label,conn_gen=conn_gen,subscription_generation=x.subscription_generation)
        return x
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
        serial_mark=serial_size(); c=await open_diag('initial')
        await check_identity(c,EVCTL)
        st=await c.v1('device.status',{},timeout=15); sd=st.get('data') or {}; ble=(sd.get('ble') or {})
        seg=serial_since(serial_mark); policy=[redact_macs(l) for l in seg.splitlines() if 'conn params policy' in l or 'central connected' in l or 'data TX subscribe' in l]
        EVCTL.add(event='ble_connection',ble_mtu=ble.get('mtu'),ble_connected=ble.get('connected'),uptime_ms=sd.get('uptime_ms'),reset_reason=sd.get('reset_reason'),subscription_generation=c.subscription_generation,conn_gen=c.conn_gen,policy_lines=policy)
        tbc=await tb_credentials_precheck(); EVCTL.add(**tbc)
        if not tbc['ok']: raise RuntimeError('TB credential recovery precheck failed')
        pc=DiagMqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='r11c1')
        pc.connect(8); sub_up=pc.subscribe(UP_TOPIC,1,5); sub_rpc=pc.subscribe(CUSTOM_RESP,1,5); await asyncio.sleep(0.4)
        pre_msgs=pc.snapshot(); up_pre=[m for m in pre_msgs if m['topic']==UP_TOPIC]; retained=[m for m in up_pre if m['retain']]; pre_non=[m for m in up_pre if not m['retain']]
        EVCTL.add(event='mqtt_preflight',sub_up=sub_up,sub_rpc=sub_rpc,conn_gen=pc.conn_gen,up_total=len(up_pre),retained_count=len(retained),pre_nonretained_count=len(pre_non),retained=[{'seq':m['seq'],'len':m['len'],'sha256':sha256(m['data'])} for m in retained],pre_nonretained=[{'seq':m['seq'],'len':m['len'],'sha256':sha256(m['data'])} for m in pre_non])
        if len(retained) or len(pre_non): raise RuntimeError(f'custom UP residual before switch retained={len(retained)} nonret={len(pre_non)}')
        sw=await ensure_custom(c); EVCTL.add(event='custom_backend',**sw)
        uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
        if int(uart.ser.baudrate)!=115200 or uart.ser.bytesize!=8 or uart.ser.parity!='N' or uart.ser.stopbits!=1: raise RuntimeError('host UART config mismatch')
        await asyncio.to_thread(uart.flush_input)
        cap=UartCapture(uart); cap.start()
        await asyncio.sleep(0.3)
        pre_u,pre_u_total=cap.slice_from(0)
        pre_ble_bytes=b''.join(x['data'] for x in c.raw_notifs)
        pre_ble_buf=c.take_data()
        pre_ble_seq=len(c.raw_notifs)
        pre_up_all=pc.snapshot(); pre_up=[m for m in pre_up_all if m['topic']==UP_TOPIC]
        EVCTL.add(event='pre_test_drain',ble_len=len(pre_ble_bytes),ble_buf_len=len(pre_ble_buf),ble_sha256=sha256(pre_ble_bytes),ble_raw_count=pre_ble_seq,mq_up_count=len(pre_up),mq_total=len(pre_up_all),uart_len=len(pre_u),uart_sha256=sha256(pre_u),uart_capture_errors=cap.errors_copy())
        if len(pre_ble_bytes) or len(pre_ble_buf) or len(pre_up) or len(pre_u): raise RuntimeError(f'pre-test residual ble={len(pre_ble_bytes)} buf={len(pre_ble_buf)} mq_up={len(pre_up)} uart={len(pre_u)}')
        pre_rd=RAW/'pre_test_drain'; pre_rd.mkdir(parents=True,exist_ok=True)
        prev={'scenario':'pre_test_drain','r':None,'ble_end':pre_ble_seq,'mq_end':len(pre_up_all),'u_end':pre_u_total,'rd':pre_rd}
        async def check_late():
            nonlocal failed,prev
            if prev is None: return None
            await asyncio.sleep(0.05)
            ble_late_raw=c.raw_notifs[prev['ble_end']:]
            ble_late_buf=c.take_data()
            mq_all=pc.snapshot(); mq_late_up=[m for m in mq_all[prev['mq_end']:] if m['topic']==UP_TOPIC]
            u_late,u_now=cap.slice_from(prev['u_end'])
            if len(ble_late_buf)==0 and len(ble_late_raw)==0 and len(mq_late_up)==0 and len(u_late)==0: return None
            rd=prev['rd']; (rd/'late_between_rounds_ble.bin').write_bytes(ble_late_buf)
            (rd/'late_between_rounds_ble.jsonl').write_text('\n'.join(json.dumps({'seq':x['seq'],'mono_ns':x['mono_ns'],'len':x['len'],'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen'],'data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False) for x in ble_late_raw)+('\n' if ble_late_raw else ''),encoding='utf-8')
            (rd/'late_between_rounds_mqtt_up.jsonl').write_text('\n'.join(json.dumps({'seq':m['seq'],'mono_ns':m['mono_ns'],'len':m['len'],'topic_role':topic_role(m['topic']),'data_b64':base64.b64encode(m['data']).decode()},ensure_ascii=False) for m in mq_late_up)+('\n' if mq_late_up else ''),encoding='utf-8')
            (rd/'late_between_rounds_uart.bin').write_bytes(u_late)
            rec={'event':'late_between_rounds_failure','previous_scenario':prev['scenario'],'previous_trial':prev['r'],'ble_len':len(ble_late_buf),'ble_raw_count':len(ble_late_raw),'mqtt_up_count':len(mq_late_up),'uart_len':len(u_late),'uart_sha256':sha256(u_late),'raw_dir':str(rd),'uart_capture_errors':cap.errors_copy()}
            EV.add(**rec); EVCTL.add(event='late_between_rounds_failure',record=rec); failed=rec; return rec
        def set_prev(scenario,tr,ble_end,mq_end,u_end,rd):
            nonlocal prev; prev={'scenario':scenario,'r':tr,'ble_end':ble_end,'mq_end':mq_end,'u_end':u_end,'rd':rd}

        # ---------------- F05 UART backlog ----------------
        scen='F05_UART_BACKLOG'; results=[]; scen_dir=RAW/'f05_uart'; 
        # initial route 0/0/1 via BLE (no pending data)
        await set_routes_ble(c,0,0,1,'R11_C1_F05UART_route0_0_1',EVCTL); await asyncio.sleep(0.15)
        for tr in range(3):
            if failed: break
            lt=await check_late()
            if lt: break
            if tr>0:
                obj,rec=await rpc_call(pc,'config.set',{'patch':{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':1}})
                rec.update({'event':'route_rpc_set','label':f'F05UART_pre{tr}','ok':bool(obj.get('ok'))}); EVCTL.add(**rec)
                if not obj.get('ok'): raise RuntimeError('F05UART route pre failed')
                getobj,grec=await rpc_call(pc,'config.get',{'domains':['datapipe']}); grec.update({'event':'route_rpc_readback','label':f'F05UART_pre{tr}'}); EVCTL.add(**grec)
                dp=(getobj.get('data') or {}).get('datapipe') or {}
                okpre=bool((dp.get('saved') or {})=={'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':1} and (dp.get('effective') or {})==(dp.get('saved') or {}) and dp.get('loopback') is False and dp.get('mqtt_exclusive') is True)
                EVCTL.add(event='route_rpc_verify',label=f'F05UART_pre{tr}',datapipe=dp,ok=okpre)
                if not okpre: raise RuntimeError(f'F05UART pre route verify failed {dp}')
                await asyncio.sleep(0.15)
            p=make_payload(4096,f'R11|C|F05UART|T{tr}|',seed=f'r11cf05u-{tr}')
            p2=make_payload(128,f'R11|C|F05UARTNEW|T{tr}|',seed=f'r11cf05unew-{tr}')
            rd=scen_dir/f'trial{tr}'; rd.mkdir(parents=True,exist_ok=True)
            ble_start=len(c.raw_notifs); mq_start=len(pc.snapshot()); u_start=cap.total_len(); serial_trial_mark=serial_size()
            t0=time.monotonic_ns()
            mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
            wait_dl=time.monotonic_ns()+1_000_000_000
            while time.monotonic_ns()<wait_dl:
                ub,_=cap.slice_from(u_start)
                if len(ub)>=256: break
                await asyncio.sleep(0.001)
            t_switch_req=time.monotonic_ns(); pre_u,pre_total=cap.slice_from(u_start)
            serial_switch_mark=serial_size(); mark_ble_sw=len(c.raw_notifs)
            obj,rec=await rpc_call(pc,'config.set',{'patch':{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':2}})
            rpc_ns=time.monotonic_ns(); rec.update({'event':'route_rpc_set','label':f'F05UART_switch{tr}','ok':bool(obj.get('ok'))}); EVCTL.add(**rec)
            if not obj.get('ok'): raise RuntimeError(f'F05UART switch failed {mask(obj)}')
            route_ev=await wait_serial_event(serial_switch_mark,'routes applied',3.0)
            route_ev['label']=f'F05UART_switch{tr}'; EVCTL.add(event='device_route_event',**route_ev)
            getobj,grec=await rpc_call(pc,'config.get',{'domains':['datapipe']}); grec.update({'event':'route_rpc_readback','label':f'F05UART_switch{tr}'}); EVCTL.add(**grec)
            dp=(getobj.get('data') or {}).get('datapipe') or {}; want2={'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':2}
            ok2=bool((dp.get('saved') or {})==want2 and (dp.get('effective') or {})==want2 and dp.get('loopback') is False and dp.get('mqtt_exclusive') is False)
            EVCTL.add(event='route_rpc_verify',label=f'F05UART_switch{tr}',datapipe=dp,ok=ok2)
            if not ok2: raise RuntimeError(f'F05UART switch readback failed {dp}')
            # drain UART old target: wait quiet 0.25s max 2s after switch response
            last_len=len(pre_u); drain_start=time.monotonic_ns(); quiet_since=drain_start; drain_dl=drain_start+2_000_000_000
            while time.monotonic_ns()<drain_dl:
                ub,_=cap.slice_from(u_start)
                if len(ub)!=last_len: last_len=len(ub); quiet_since=time.monotonic_ns()
                elif time.monotonic_ns()-quiet_since>=250_000_000: break
                await asyncio.sleep(0.002)
            t_drain_end=time.monotonic_ns()
            # post-switch quiet window 0.3s for old target late bytes while route BLE only
            await asyncio.sleep(0.3); t_quiet_end=time.monotonic_ns()
            old_u_full,oldu_total=cap.slice_from(u_start)
            ble_before_new=list(c.raw_notifs[ble_start:])
            old_ble_bytes=b''.join(x['data'] for x in ble_before_new)
            stale_ble_old=len(old_ble_bytes)
            # new marker to BLE
            t_new=time.monotonic_ns(); p2_write=pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
            wait_dl=time.monotonic_ns()+3_000_000_000; new_ble_bytes=b''
            while time.monotonic_ns()<wait_dl:
                raw_new=c.raw_notifs[ble_start:]
                new_ble_bytes=b''.join(x['data'] for x in raw_new)
                if len(new_ble_bytes)>=128: break
                await asyncio.sleep(0.001)
            await asyncio.sleep(0.2); t_tail_end=time.monotonic_ns()
            u_end_total=cap.total_len(); u_tail,tmp=cap.slice_from(oldu_total); # bytes after old capture start? need after p2 new
            # UART bytes after t_new should be zero (route MQTT->BLE only)
            u_after_new=cap.slice_segs(u_start,u_end_total)
            # compute uart bytes with mono_ns >= t_new
            u_new_window=bytearray()
            for s in cap.slice_segs(u_start,u_end_total):
                if s['mono_ns']>=t_new: u_new_window.extend(s['data'])
            ble_buf=c.take_data(); ble_end=len(c.raw_notifs); mq_end=len(pc.snapshot())
            ble_all_round=list(c.raw_notifs[ble_start:ble_end])
            # phases cuts
            cuts=[('pre_switch',t0,t_switch_req),('rpc_inflight',t_switch_req,rpc_ns),('draining',rpc_ns,t_drain_end),('post_quiet',t_drain_end,t_new),('new_marker',t_new,None)]
            ble_saved=save_ble_phases_list(rd,ble_all_round,t0,cuts)
            u_all_bytes,u_tot=cap.slice_from(u_start); u_saved=save_uart_phases(rd,cap,u_start,u_tot,t0,cuts)
            (rd/'sent_old.bin').write_bytes(p); (rd/'sent_new.bin').write_bytes(p2)
            (rd/'ble_received.bin').write_bytes(ble_saved['bytes']); (rd/'ble_buffer.bin').write_bytes(ble_buf); (rd/'uart_received.bin').write_bytes(u_saved['bytes'])
            # MQTT UP data messages only
            mq_round=[m for m in pc.snapshot()[mq_start:mq_end] if m['topic']==UP_TOPIC]
            (rd/'mqtt_up_messages.jsonl').write_text('\n'.join(json.dumps({'seq':m['seq'],'mono_ns':m['mono_ns'],'len':m['len'],'retain':m['retain'],'sha256':sha256(m['data']),'data_b64':base64.b64encode(m['data']).decode()},ensure_ascii=False) for m in mq_round)+('\n' if mq_round else ''),encoding='utf-8')
            save_serial_excerpt(rd,serial_trial_mark)
            pre_info=prefix_info(pre_u,p); old_total_info=prefix_info(old_u_full,p); ble_new=prefix_info(new_ble_bytes,p2)
            backlog=bool(len(pre_u)>=256 and len(pre_u)<len(p))
            ok=bool(backlog and pre_info['is_prefix'] and old_total_info['is_prefix'] and stale_ble_old==0 and ble_new['exact'] and len(new_ble_bytes)==128 and len(u_new_window)==0 and len(cap.errors_copy())==0 and route_ev.get('found') and len(mq_round)==0 and ble_buf==ble_saved['bytes'])
            rec={'event':'f05_uart','scenario':scen,'trial':tr,'ok':ok,'backlog_established':backlog,'covered':bool(backlog),'route':[0,0,1],'route_after':[0,0,2],
                 't_start_ns':t0,'t_switch_req_ns':t_switch_req,'t_rpc_done_ns':rpc_ns,'t_drain_end_ns':t_drain_end,'t_quiet_end_ns':t_quiet_end,'t_new_marker_ns':t_new,'t_tail_end_ns':t_tail_end,
                 'old_payload_len':len(p),'old_payload_sha256':sha256(p),'new_payload_len':len(p2),'new_payload_sha256':sha256(p2),'pub_mid_old':mid,'pub_mid_new':p2_write,
                 'pre_switch_uart_len':len(pre_u),'pre_switch_uart_sha256':sha256(pre_u),'pre_switch_prefix':pre_info,
                 'uart_total_old_len':len(old_u_full),'uart_total_old_sha256':sha256(old_u_full),'uart_total_prefix':old_total_info,
                 'uart_draining_len':len(ble_saved.get('phases',{}).get('dummy',b'')) if False else len(u_saved['phases'].get('draining',b'')),
                 'uart_phases':{k:{'len':len(v),'sha256':sha256(v)} for k,v in u_saved['phases'].items()},
                 'ble_old_bytes_len':stale_ble_old,'ble_new_len':len(new_ble_bytes),'ble_new_sha256':sha256(new_ble_bytes),'ble_new_compare':ble_new,'ble_phases':{k:{'len':len(v),'sha256':sha256(v)} for k,v in ble_saved['phases'].items()},
                 'uart_after_new_len':len(u_new_window),'uart_after_new_sha256':sha256(bytes(u_new_window)),'ble_callback_equals_buffer':bool(ble_buf==ble_saved['bytes']),'ble_buffer_sha256':sha256(ble_buf),'route_event':route_ev,'mqtt_up_count':len(mq_round),'uart_capture_errors':cap.errors_copy(),'raw_dir':str(rd)}
            (rd/'round_record.json').write_text(json.dumps(rec,ensure_ascii=False,indent=1),encoding='utf-8')
            EV.add(**rec); results.append(rec)
            print('F05_UART',tr,'ok',ok,'backlog',backlog,'pre',len(pre_u),'oldtot',len(old_u_full),'prefix',old_total_info['is_prefix'],'staleB',stale_ble_old,'newB',len(new_ble_bytes),ble_new['exact'],'uAfterNew',len(u_new_window),'routeEv',route_ev.get('found'),flush=True)
            if not ok:
                failed=rec; EV.add(event='first_failure',scenario=scen,trial=tr,record=rec); break
            set_prev(scen,tr,len(c.raw_notifs),len(pc.snapshot()),u_tot,rd)
        await check_late() if failed is None else None

        # ---------------- F05 BLE backlog route switch ----------------
        if failed is None:
            scen='F05_BLE_ROUTE_SWITCH'; results2=[]; scen_dir=RAW/'f05_ble'
            # set route 0/0/2 via BLE before trial
            await set_routes_ble(c,0,0,2,'R11_C1_F05BLE_route0_0_2',EVCTL); await asyncio.sleep(0.15)
            for tr in range(3):
                if failed: break
                lt=await check_late()
                if lt: break
                if tr>0:
                    obj,rec=await rpc_call(pc,'config.set',{'patch':{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':2}}); rec.update({'event':'route_rpc_set','label':f'F05BLE_pre{tr}','ok':bool(obj.get('ok'))}); EVCTL.add(**rec)
                    if not obj.get('ok'): raise RuntimeError('F05BLE pre route set failed')
                    getobj,grec=await rpc_call(pc,'config.get',{'domains':['datapipe']}); grec.update({'event':'route_rpc_readback','label':f'F05BLE_pre{tr}'}); EVCTL.add(**grec)
                    dp=(getobj.get('data') or {}).get('datapipe') or {}; want0={'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':2}
                    okpre=bool((dp.get('saved') or {})==want0 and (dp.get('effective') or {})==want0 and dp.get('loopback') is False and dp.get('mqtt_exclusive') is False)
                    EVCTL.add(event='route_rpc_verify',label=f'F05BLE_pre{tr}',datapipe=dp,ok=okpre)
                    if not okpre: raise RuntimeError(f'F05BLE pre route verify failed {dp}')
                    await asyncio.sleep(0.15)
                p=make_payload(4096,f'R11|C|F05BLE|T{tr}|',seed=f'r11cf05b-{tr}')
                p2=make_payload(128,f'R11|C|F05BLENEW|T{tr}|',seed=f'r11cf05bnew-{tr}')
                rd=scen_dir/f'trial{tr}'; rd.mkdir(parents=True,exist_ok=True)
                ble_start=len(c.raw_notifs); mq_start=len(pc.snapshot()); u_start=cap.total_len(); serial_trial_mark=serial_size(); t0=time.monotonic_ns()
                mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
                wait_dl=time.monotonic_ns()+2_000_000_000
                while time.monotonic_ns()<wait_dl:
                    bnow=b''.join(x['data'] for x in c.raw_notifs[ble_start:])
                    if len(bnow)>=253: break
                    await asyncio.sleep(0.001)
                t_switch_req=time.monotonic_ns(); pre_ble_list=list(c.raw_notifs[ble_start:]); pre_ble_bytes=b''.join(x['data'] for x in pre_ble_list)
                serial_switch_mark=serial_size(); mark_ble_sw=len(c.raw_notifs)
                obj,rec=await rpc_call(pc,'config.set',{'patch':{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':1}}); rpc_ns=time.monotonic_ns(); rec.update({'event':'route_rpc_set','label':f'F05BLE_switch{tr}','ok':bool(obj.get('ok'))}); EVCTL.add(**rec)
                if not obj.get('ok'): raise RuntimeError(f'F05BLE switch failed {mask(obj)}')
                route_ev=await wait_serial_event(serial_switch_mark,'routes applied',3.0); route_ev['label']=f'F05BLE_switch{tr}'; EVCTL.add(event='device_route_event',**route_ev)
                getobj,grec=await rpc_call(pc,'config.get',{'domains':['datapipe']}); grec.update({'event':'route_rpc_readback','label':f'F05BLE_switch{tr}'}); EVCTL.add(**grec)
                dp=(getobj.get('data') or {}).get('datapipe') or {}; want1={'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':1}
                ok1=bool((dp.get('saved') or {})==want1 and (dp.get('effective') or {})==want1 and dp.get('loopback') is False and dp.get('mqtt_exclusive') is True)
                EVCTL.add(event='route_rpc_verify',label=f'F05BLE_switch{tr}',datapipe=dp,ok=ok1)
                if not ok1: raise RuntimeError(f'F05BLE switch readback failed {dp}')
                # drain BLE queued old notifications: monitor until quiet 1.0s max 4s after switch
                last_len=len(pre_ble_bytes); quiet_since=time.monotonic_ns(); drain_dl=quiet_since+4_000_000_000
                while time.monotonic_ns()<drain_dl:
                    bnow=b''.join(x['data'] for x in c.raw_notifs[ble_start:])
                    if len(bnow)!=last_len: last_len=len(bnow); quiet_since=time.monotonic_ns()
                    elif time.monotonic_ns()-quiet_since>=1_000_000_000: break
                    await asyncio.sleep(0.01)
                t_drain_end=time.monotonic_ns()
                await asyncio.sleep(0.3); t_quiet_end=time.monotonic_ns()
                old_ble_all=b''.join(x['data'] for x in c.raw_notifs[ble_start:])
                # UART old/drain must be zero before new marker
                stale_u,ustmp=cap.slice_from(u_start); stale_u_len=len(stale_u)
                t_new=time.monotonic_ns(); p2_mid=pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
                wait_dl=time.monotonic_ns()+3_000_000_000; new_u=b''
                while time.monotonic_ns()<wait_dl:
                    new_u,tmp=cap.slice_from(u_start)
                    if len(new_u)>=128: break
                    await asyncio.sleep(0.001)
                # new marker route to UART; capture until 128 + tail 0.2
                await asyncio.sleep(0.2); t_tail_end=time.monotonic_ns()
                new_u_full,new_u_total=cap.slice_from(u_start)
                # bytes of UART after t_new only
                u_new_window=bytearray()
                for s in cap.slice_segs(u_start,new_u_total):
                    if s['mono_ns']>=t_new: u_new_window.extend(s['data'])
                ble_buf=c.take_data(); ble_end=len(c.raw_notifs); ble_all_round=list(c.raw_notifs[ble_start:ble_end]); mq_end=len(pc.snapshot())
                cuts=[('pre_switch',t0,t_switch_req),('rpc_inflight',t_switch_req,rpc_ns),('draining',rpc_ns,t_drain_end),('post_quiet',t_drain_end,t_new),('new_marker',t_new,None)]
                ble_saved=save_ble_phases_list(rd,ble_all_round,t0,cuts)
                u_saved=save_uart_phases(rd,cap,u_start,new_u_total,t0,cuts)
                (rd/'sent_old.bin').write_bytes(p); (rd/'sent_new.bin').write_bytes(p2)
                (rd/'ble_received.bin').write_bytes(ble_saved['bytes']); (rd/'ble_buffer.bin').write_bytes(ble_buf); (rd/'uart_received.bin').write_bytes(u_saved['bytes'])
                save_serial_excerpt(rd,serial_trial_mark)
                pre_prefix=prefix_info(pre_ble_bytes,p); old_ble_prefix=prefix_info(old_ble_all,p); new_u_info=analyze_pair(p2,bytes(u_new_window))
                # BLE bytes after new marker should be zero (route switched to UART)
                ble_after_new=bytearray()
                for x in ble_all_round:
                    if x['mono_ns']>=t_new: ble_after_new.extend(x['data'])
                backlog=bool(len(pre_ble_bytes)>=253 and len(pre_ble_bytes)<len(p))
                ok=bool(backlog and pre_prefix['is_prefix'] and old_ble_prefix['is_prefix'] and len(stale_u)==0 and new_u_info['length_equal'] and new_u_info['first_diff'] is None and len(ble_after_new)==0 and route_ev.get('found') and len(cap.errors_copy())==0 and ble_buf==ble_saved['bytes'])
                rec={'event':'f05_ble','scenario':scen,'trial':tr,'ok':ok,'backlog_established':backlog,'covered':bool(backlog),'route':[0,0,2],'route_after':[0,0,1],
                     't_start_ns':t0,'t_switch_req_ns':t_switch_req,'t_rpc_done_ns':rpc_ns,'t_drain_end_ns':t_drain_end,'t_quiet_end_ns':t_quiet_end,'t_new_marker_ns':t_new,'t_tail_end_ns':t_tail_end,
                     'old_payload_len':len(p),'old_payload_sha256':sha256(p),'new_payload_len':len(p2),'new_payload_sha256':sha256(p2),'pub_mid_old':mid,'pub_mid_new':p2_mid,
                     'pre_switch_ble_len':len(pre_ble_bytes),'pre_switch_ble_sha256':sha256(pre_ble_bytes),'pre_switch_prefix':pre_prefix,
                     'old_ble_total_len':len(old_ble_all),'old_ble_total_sha256':sha256(old_ble_all),'old_ble_prefix':old_ble_prefix,
                     'ble_phases':{k:{'len':len(v),'sha256':sha256(v)} for k,v in ble_saved['phases'].items()},'uart_phases':{k:{'len':len(v),'sha256':sha256(v)} for k,v in u_saved['phases'].items()},
                     'stale_uart_before_new_len':stale_u_len,'stale_uart_before_new_sha256':sha256(stale_u),'new_uart_len':len(u_new_window),'new_uart_sha256':sha256(bytes(u_new_window)),'new_uart_compare':new_u_info,'ble_after_new_len':len(ble_after_new),'ble_callback_equals_buffer':bool(ble_buf==ble_saved['bytes']),'ble_buffer_sha256':sha256(ble_buf),'route_event':route_ev,'uart_capture_errors':cap.errors_copy(),'raw_dir':str(rd)}
                (rd/'round_record.json').write_text(json.dumps(rec,ensure_ascii=False,indent=1),encoding='utf-8')
                EV.add(**rec); results2.append(rec)
                print('F05_BLE',tr,'ok',ok,'backlog',backlog,'pre',len(pre_ble_bytes),'oldtot',len(old_ble_all),'prefix',old_ble_prefix['is_prefix'],'staleU',len(stale_u),'newU',len(u_new_window),new_u_info['first_diff'],'bleAfterNew',len(ble_after_new),'routeEv',route_ev.get('found'),flush=True)
                if not ok:
                    failed=rec; EV.add(event='first_failure',scenario=scen,trial=tr,record=rec); break
                set_prev(scen,tr,ble_end,mq_end,new_u_total,rd)
            await check_late() if failed is None else None

        # ---------------- F06 unsubscribe / resubscribe ----------------
        if failed is None:
            scen='F06_UNSUB_RESUB'; results3=[]; scen_dir=RAW/'f06_unsub'
            await set_routes_ble(c,0,0,2,'R11_C1_F06UNSUB_route0_0_2',EVCTL); await asyncio.sleep(0.15)
            for tr in range(3):
                if failed: break
                lt=await check_late()
                if lt: break
                p=make_payload(4096,f'R11|C|F06UNSUB|T{tr}|',seed=f'r11cf06u-{tr}')
                p2=make_payload(128,f'R11|C|F06UNSUBNEW|T{tr}|',seed=f'r11cf06unew-{tr}')
                rd=scen_dir/f'trial{tr}'; rd.mkdir(parents=True,exist_ok=True)
                ble_start=len(c.raw_notifs); mq_start=len(pc.snapshot()); u_start=cap.total_len(); serial_trial_mark=serial_size(); t0=time.monotonic_ns()
                mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
                wait_dl=time.monotonic_ns()+2_000_000_000
                while time.monotonic_ns()<wait_dl:
                    b=b''.join(x['data'] for x in c.raw_notifs[ble_start:])
                    if len(b)>=256: break
                    await asyncio.sleep(0.001)
                t_unsub_req=time.monotonic_ns(); pre_bytes=b''.join(x['data'] for x in c.raw_notifs[ble_start:])
                serial_off_mark=serial_size()
                sub_before=c.subscription_generation
                await c.cli.stop_notify(DATA_TX); c.subscription_generation+=1; gen_unsub=c.subscription_generation
                ev_off=await wait_serial_event(serial_off_mark,'data TX subscribe off',3.0); ev_off['label']=f'F06UNSUB_off{tr}'; EVCTL.add(event='device_sub_event',**ev_off)
                await asyncio.sleep(0.4); t_during_end=time.monotonic_ns()
                await asyncio.sleep(0.2); t_before_resub=time.monotonic_ns()
                serial_on_mark=serial_size()
                await c.cli.start_notify(DATA_TX,c._on_data); c.subscription_generation+=1; gen_resub=c.subscription_generation
                ev_on=await wait_serial_event(serial_on_mark,'data TX subscribe on',3.0); ev_on['label']=f'F06UNSUB_on{tr}'; EVCTL.add(event='device_sub_event',**ev_on)
                await asyncio.sleep(0.6); t_early_end=time.monotonic_ns()
                await asyncio.sleep(0.6); t_quiet_end=time.monotonic_ns()
                # new marker
                t_new=time.monotonic_ns(); p2_mid=pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
                wait_dl=time.monotonic_ns()+3_000_000_000; new_bytes=b''
                while time.monotonic_ns()<wait_dl:
                    allb=b''.join(x['data'] for x in c.raw_notifs[ble_start:])
                    # new marker bytes after t_new; just compare suffix? better slice by time
                    res=bytearray()
                    for x in c.raw_notifs[ble_start:]:
                        if x['mono_ns']>=t_new: res.extend(x['data'])
                    new_bytes=bytes(res)
                    if len(new_bytes)>=128: break
                    await asyncio.sleep(0.001)
                await asyncio.sleep(0.2); t_tail_end=time.monotonic_ns()
                ble_buf=c.take_data(); ble_end=len(c.raw_notifs); mq_end=len(pc.snapshot()); u_end_total=cap.total_len()
                ble_round=list(c.raw_notifs[ble_start:ble_end])
                ble_cb=b''.join(x['data'] for x in ble_round)
                cuts=[('pre_unsub',t0,t_unsub_req),('during_unsub',t_unsub_req,t_before_resub),('resub_early',t_before_resub,t_early_end),('resub_quiet',t_early_end,t_quiet_end),('new_marker',t_new,None)]
                ble_saved=save_ble_phases_list(rd,ble_round,t0,cuts)
                u_saved=save_uart_phases(rd,cap,u_start,u_end_total,t0,cuts)
                (rd/'sent_old.bin').write_bytes(p); (rd/'sent_new.bin').write_bytes(p2)
                (rd/'ble_received.bin').write_bytes(ble_saved['bytes']); (rd/'ble_buffer.bin').write_bytes(ble_buf); (rd/'uart_received.bin').write_bytes(u_saved['bytes'])
                save_serial_excerpt(rd,serial_trial_mark)
                pre_prefix=prefix_info(pre_bytes,p)
                old_bytes_before_new=b''.join(x['data'] for x in ble_round if x['mono_ns']<t_new)
                old_before_new_info=prefix_info(old_bytes_before_new,p)
                quiet_bytes=ble_saved['phases'].get('resub_quiet',b'')
                new_after=b''.join(x['data'] for x in ble_round if x['mono_ns']>=t_new)
                new_after_info=analyze_pair(p2,new_after)
                backlog=bool(len(pre_bytes)>=253 and len(pre_bytes)<len(p))
                ok=bool(backlog and pre_prefix['is_prefix'] and old_before_new_info['is_prefix'] and len(quiet_bytes)==0 and new_after_info['length_equal'] and new_after_info['first_diff'] is None and len(u_saved['bytes'])==0 and ev_off.get('found') and ev_on.get('found') and len(cap.errors_copy())==0 and ble_buf==ble_cb)
                rec={'event':'f06_unsub','scenario':scen,'trial':tr,'ok':ok,'backlog_established':backlog,'covered':bool(backlog),'route':[0,0,2],
                     't_start_ns':t0,'t_unsub_req_ns':t_unsub_req,'t_during_end_ns':t_during_end,'t_before_resub_ns':t_before_resub,'t_early_end_ns':t_early_end,'t_quiet_end_ns':t_quiet_end,'t_new_marker_ns':t_new,'t_tail_end_ns':t_tail_end,
                     'old_payload_len':len(p),'old_payload_sha256':sha256(p),'new_payload_len':len(p2),'new_payload_sha256':sha256(p2),'pub_mid_old':mid,'pub_mid_new':p2_mid,
                     'sub_gen_before':sub_before,'sub_gen_unsub':gen_unsub,'sub_gen_resub':gen_resub,
                     'pre_unsub_ble_len':len(pre_bytes),'pre_unsub_ble_sha256':sha256(pre_bytes),'pre_unsub_prefix':pre_prefix,
                     'ble_phases':{k:{'len':len(v),'sha256':sha256(v)} for k,v in ble_saved['phases'].items()},
                     'old_before_new_len':len(old_bytes_before_new),'old_before_new_sha256':sha256(old_bytes_before_new),'old_before_new_prefix':old_before_new_info,
                     'resub_early_len':len(ble_saved['phases'].get('resub_early',b'')),'resub_early_prefix':prefix_info(ble_saved['phases'].get('resub_early',b''),p) if len(ble_saved['phases'].get('resub_early',b'')) else None,
                     'resub_quiet_len':len(quiet_bytes),'resub_quiet_sha256':sha256(quiet_bytes),'new_after_len':len(new_after),'new_after_sha256':sha256(new_after),'new_after_compare':new_after_info,
                     'uart_total_len':len(u_saved['bytes']),'uart_sha256':sha256(u_saved['bytes']),'ble_callback_equals_buffer':bool(ble_buf==ble_cb),'ble_buffer_sha256':sha256(ble_buf),'ble_callback_sha256':sha256(ble_cb),
                     'device_off_event':ev_off,'device_on_event':ev_on,'uart_capture_errors':cap.errors_copy(),'raw_dir':str(rd)}
                (rd/'round_record.json').write_text(json.dumps(rec,ensure_ascii=False,indent=1),encoding='utf-8')
                EV.add(**rec); results3.append(rec)
                print('F06_UNSUB',tr,'ok',ok,'backlog',backlog,'pre',len(pre_bytes),'early',rec['resub_early_len'],'quiet',len(quiet_bytes),'new',len(new_after),new_after_info['first_diff'],'uart',len(u_saved['bytes']),'off',ev_off.get('found'),'on',ev_on.get('found'),flush=True)
                if not ok:
                    failed=rec; EV.add(event='first_failure',scenario=scen,trial=tr,record=rec); break
                set_prev(scen,tr,ble_end,mq_end,u_end_total,rd)
            await check_late() if failed is None else None

        # ---------------- F06 disconnect / reconnect ----------------
        if failed is None:
            scen='F06_DISCONNECT'; results4=[]; scen_dir=RAW/'f06_disconnect'
            # close persistent session; open fresh per trial
            try: await c.close()
            except Exception: pass
            c=None
            late_prev=None
            for tr in range(3):
                if failed: break
                c_old=await open_diag(f'f06disc_old_t{tr}')
                try:
                    await check_identity(c_old,EVCTL)
                    # route 0/0/2: use BLE set for first trial, RPC otherwise; ensure before
                    if tr==0:
                        await set_routes_ble(c_old,0,0,2,'R11_C1_F06DISC_route0_0_2',EVCTL); await asyncio.sleep(0.15)
                    else:
                        obj,rec=await rpc_call(pc,'config.set',{'patch':{'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':2}}); rec.update({'event':'route_rpc_set','label':f'F06DISC_pre{tr}','ok':bool(obj.get('ok'))}); EVCTL.add(**rec)
                        if not obj.get('ok'): raise RuntimeError('F06DISC pre route set failed')
                        await asyncio.sleep(0.15)
                    if late_prev is not None:
                        u_late,_=cap.slice_from(late_prev['u_end'])
                        mq_all_late=pc.snapshot(); mq_late_up=[m for m in mq_all_late[late_prev['mq_end']:] if m['topic']==UP_TOPIC]
                        if len(u_late) or len(mq_late_up):
                            lrd=late_prev['rd']; (lrd/'late_between_rounds_uart.bin').write_bytes(u_late)
                            lrec={'event':'late_between_rounds_failure','previous_scenario':'F06_DISCONNECT','previous_trial':late_prev['trial'],'uart_len':len(u_late),'uart_sha256':sha256(u_late),'mqtt_up_count':len(mq_late_up),'raw_dir':str(lrd)}
                            EV.add(**lrec); EVCTL.add(event='late_between_rounds_failure',record=lrec); failed=lrec; break
                    p=make_payload(4096,f'R11|C|F06DISC|T{tr}|',seed=f'r11cf06d-{tr}')
                    p2=make_payload(128,f'R11|C|F06DISCNEW|T{tr}|',seed=f'r11cf06dnew-{tr}')
                    rd=scen_dir/f'trial{tr}'; rd.mkdir(parents=True,exist_ok=True)
                    mq_start=len(pc.snapshot()); u_start=cap.total_len(); serial_trial_mark=serial_size(); t0=time.monotonic_ns()
                    old_ble_start=len(c_old.raw_notifs)
                    mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5)
                    wait_dl=time.monotonic_ns()+2_000_000_000
                    while time.monotonic_ns()<wait_dl:
                        b=b''.join(x['data'] for x in c_old.raw_notifs[old_ble_start:])
                        if len(b)>=256: break
                        await asyncio.sleep(0.001)
                    t_disc_req=time.monotonic_ns(); pre_bytes=b''.join(x['data'] for x in c_old.raw_notifs[old_ble_start:])
                    old_notifs=list(c_old.raw_notifs[old_ble_start:])
                    serial_disc_mark=serial_size()
                    try: await c_old.close()
                    except Exception: pass
                    # capture device events for disconnect
                    ev_off=await wait_serial_event(serial_disc_mark,'data TX subscribe off',3.0); ev_off['label']=f'F06DISC_off{tr}'; EVCTL.add(event='device_sub_event',**ev_off)
                    ev_disc=await wait_serial_event(serial_disc_mark,'central disconnected',3.0); ev_disc['label']=f'F06DISC_disconnect{tr}'; EVCTL.add(event='device_ble_event',**ev_disc)
                    await asyncio.sleep(0.7)
                    serial_conn_mark=serial_size()
                    c_new=await open_diag(f'f06disc_new_t{tr}')
                    try:
                        await check_identity(c_new,EVCTL)
                        ev_conn=await wait_serial_event(serial_conn_mark,'central connected',3.0); ev_conn['label']=f'F06DISC_connect{tr}'; EVCTL.add(event='device_ble_event',**ev_conn)
                        ev_on=await wait_serial_event(serial_conn_mark,'data TX subscribe on',3.0); ev_on['label']=f'F06DISC_on{tr}'; EVCTL.add(event='device_sub_event',**ev_on)
                        await asyncio.sleep(0.5); t_post_reconnect=time.monotonic_ns()
                        new_old_after=b''.join(x['data'] for x in c_new.raw_notifs)
                        new_old_after_buf=c_new.take_data()
                        await asyncio.sleep(0.5); t_post_quiet=time.monotonic_ns()
                        new_old_quiet=b''.join(x['data'] for x in c_new.raw_notifs)
                        new_old_quiet_buf=c_new.take_data()
                        # new marker
                        t_new=time.monotonic_ns(); p2_mid=pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
                        wait_dl=time.monotonic_ns()+3_000_000_000; new_bytes=b''
                        while time.monotonic_ns()<wait_dl:
                            res=bytearray()
                            for x in c_new.raw_notifs:
                                if x['mono_ns']>=t_new: res.extend(x['data'])
                            new_bytes=bytes(res)
                            if len(new_bytes)>=128: break
                            await asyncio.sleep(0.001)
                        await asyncio.sleep(0.2); t_tail_end=time.monotonic_ns()
                        ble_buf=c_new.take_data(); ble_new_end=len(c_new.raw_notifs); mq_end=len(pc.snapshot()); u_end_total=cap.total_len()
                        # save old session notifications (pre only; capture any callbacks after close if any)
                        old_ble_round=list(old_notifs)
                        # new session notifications split phases
                        new_round=list(c_new.raw_notifs[:ble_new_end])
                        cuts_old=[('pre_disconnect',t0,t_disc_req),('post_disconnect',t_disc_req,None)]
                        cuts_new=[('post_reconnect',t_post_reconnect,t_new),('new_marker',t_new,None)]
                        old_saved=save_ble_phases_list(rd,old_ble_round,t0,cuts_old)
                        # avoid overwriting ble_notifications.jsonl: save new under ble_new_notifications.jsonl
                        new_saved=save_ble_phases_list(rd,new_round,t0,cuts_new)
                        # rename ble notifications file to separate
                        (rd/'ble_notifications.jsonl').rename(rd/'ble_new_notifications.jsonl')
                        # save old again to old file
                        lines=[]
                        for i,x in enumerate(old_ble_round):
                            lines.append(json.dumps({'round_notif_index':i,'global_seq':x['seq'],'conn_gen':x['conn_gen'],'sub_gen':x['sub_gen'],'mono_ns':x['mono_ns'],'rel_ns':x['mono_ns']-t0,'len':x['len'],'sha256':hashlib.sha256(x['data']).hexdigest(),'phase':phase_of(x['mono_ns'],cuts_old),'data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False))
                        (rd/'ble_old_notifications.jsonl').write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
                        u_saved=save_uart_phases(rd,cap,u_start,u_end_total,t0,[('whole',t0,None)])
                        (rd/'sent_old.bin').write_bytes(p); (rd/'sent_new.bin').write_bytes(p2)
                        (rd/'ble_received.bin').write_bytes(old_saved['bytes']+new_saved['bytes']); (rd/'ble_buffer.bin').write_bytes(ble_buf)
                        save_serial_excerpt(rd,serial_trial_mark)
                        pre_prefix=prefix_info(pre_bytes,p); new_info=analyze_pair(p2,new_bytes)
                        backlog=bool(len(pre_bytes)>=253 and len(pre_bytes)<len(p))
                        new_before_new=b''.join(x['data'] for x in new_round if x['mono_ns']<t_new)
                        ok=bool(backlog and pre_prefix['is_prefix'] and len(new_old_after)==0 and len(new_old_after_buf)==0 and len(new_old_quiet)==0 and len(new_old_quiet_buf)==0 and len(new_before_new)==0 and new_info['length_equal'] and new_info['first_diff'] is None and len(u_saved['bytes'])==0 and ev_off.get('found') and ev_disc.get('found') and ev_conn.get('found') and ev_on.get('found') and len(cap.errors_copy())==0)
                        rec={'event':'f06_disconnect','scenario':scen,'trial':tr,'ok':ok,'backlog_established':backlog,'covered':bool(backlog),'route':[0,0,2],
                             't_start_ns':t0,'t_disconnect_req_ns':t_disc_req,'t_post_reconnect_ns':t_post_reconnect,'t_post_quiet_ns':t_post_quiet,'t_new_marker_ns':t_new,'t_tail_end_ns':t_tail_end,
                             'old_payload_len':len(p),'old_payload_sha256':sha256(p),'new_payload_len':len(p2),'new_payload_sha256':sha256(p2),'pub_mid_old':mid,'pub_mid_new':p2_mid,
                             'old_session_conn_gen':c_old.conn_gen,'new_session_conn_gen':c_new.conn_gen,
                             'pre_disconnect_ble_len':len(pre_bytes),'pre_disconnect_ble_sha256':sha256(pre_bytes),'pre_disconnect_prefix':pre_prefix,
                             'old_ble_phases':{k:{'len':len(v),'sha256':sha256(v)} for k,v in old_saved['phases'].items()},'new_ble_phases':{k:{'len':len(v),'sha256':sha256(v)} for k,v in new_saved['phases'].items()},
                             'old_after_reconnect_len':len(new_old_after),'old_after_reconnect_buf_len':len(new_old_after_buf),'old_after_reconnect_sha256':sha256(new_old_after),
                             'old_quiet_len':len(new_old_quiet),'old_quiet_buf_len':len(new_old_quiet_buf),'old_quiet_sha256':sha256(new_old_quiet),
                             'new_before_marker_len':len(new_before_new),'new_after_len':len(new_bytes),'new_after_sha256':sha256(new_bytes),'new_after_compare':new_info,
                             'uart_total_len':len(u_saved['bytes']),'uart_sha256':sha256(u_saved['bytes']),'uart_capture_errors':cap.errors_copy(),
                             'device_events':{'sub_off':ev_off,'disconnect':ev_disc,'connect':ev_conn,'sub_on':ev_on},'raw_dir':str(rd)}
                        (rd/'round_record.json').write_text(json.dumps(rec,ensure_ascii=False,indent=1),encoding='utf-8')
                        EV.add(**rec); results4.append(rec)
                        print('F06_DISC',tr,'ok',ok,'backlog',backlog,'pre',len(pre_bytes),'oldAfter',len(new_old_after),len(new_old_after_buf),'oldQuiet',len(new_old_quiet),len(new_old_quiet_buf),'new',len(new_bytes),new_info['first_diff'],'uart',len(u_saved['bytes']),'events',ev_off.get('found'),ev_disc.get('found'),ev_conn.get('found'),ev_on.get('found'),flush=True)
                        if not ok:
                            failed=rec; EV.add(event='first_failure',scenario=scen,trial=tr,record=rec); break
                        late_prev={'trial':tr,'u_end':u_end_total,'mq_end':mq_end,'rd':rd}
                        prev=None
                    finally:
                        try: await c_new.close()
                        except Exception: pass
                finally:
                    try: await c_old.close()
                    except Exception: pass
                await asyncio.sleep(0.2)
        overall=bool(failed is None)
        EVCTL.add(event='summary',phase='C1_F05_F06_round11',overall_ok=overall,failed=failed is not None,
                  scenarios_note='F05 UART backlog, F05 BLE route switch, F06 disconnect/reconnect, F06 unsubscribe/resubscribe each 3 trials; raw pre/drain/post bytes and serial device events saved; unpreserved conditions marked covered=false if backlog not established.')
        print('SUMMARY',json.dumps({'overall_ok':overall,'failed':failed is not None},ensure_ascii=False),flush=True)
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
