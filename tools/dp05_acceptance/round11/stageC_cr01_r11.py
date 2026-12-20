import asyncio, sys, json, time, hashlib, base64, re, os, threading, traceback
from pathlib import Path
from bleak import BleakClient
sys.path.insert(0, '/tmp/dp07c-r11-20261220')
from dp07a_lib import *

EV=Evidence('/tmp/dp07c-r11-20261220/evidence/stageC_cr01_rounds_r11.jsonl', reset=True)
EVCTL=Evidence('/tmp/dp07c-r11-20261220/evidence/stageC_cr01_control_r11.jsonl', reset=True)
RAW=Path('/tmp/dp07c-r11-20261220/evidence/stageC_cr01_raw'); RAW.mkdir(parents=True,exist_ok=True)

def redact_macs(s): return re.sub(r'(?i)(?<![0-9a-f])([0-9a-f]{2}:){5}[0-9a-f]{2}(?![0-9a-f])','<mac>',s)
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
def phase_of(ns,cuts):
    for name,a,b in cuts:
        if (a is None or ns>=a) and (b is None or ns<b): return name
    return 'other'
def save_ble_phases(rd,notifs,t_start,cuts,jsonl_name='ble_notifications.jsonl',prefix='ble'):
    lines=[]; phase_bytes={}; cum=0
    for i,x in enumerate(notifs):
        ph=phase_of(x['mono_ns'],cuts); phase_bytes.setdefault(ph,bytearray()).extend(x['data'])
        lines.append(json.dumps({'round_notif_index':i,'global_seq':x['seq'],'conn_gen':x['conn_gen'],'sub_gen':x['sub_gen'],'mono_ns':x['mono_ns'],'rel_ns':x['mono_ns']-t_start,'len':x['len'],'cumulative':cum+x['len'],'sha256':hashlib.sha256(x['data']).hexdigest(),'phase':ph,'data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False))
        cum+=x['len']
    (rd/jsonl_name).write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
    for ph,data in phase_bytes.items(): (rd/f'{prefix}_{ph}.bin').write_bytes(bytes(data))
    return {'all':notifs,'bytes':b''.join(x['data'] for x in notifs),'phases':{k:bytes(v) for k,v in phase_bytes.items()}}
def save_uart_phases(rd,cap,u_start,u_end,t_start,cuts):
    segs=cap.slice_segs(u_start,u_end); lines=[]; phase_bytes={}; cum=0; allb=bytearray()
    for i,s in enumerate(segs):
        ph=phase_of(s['mono_ns'],cuts); phase_bytes.setdefault(ph,bytearray()).extend(s['data']); allb.extend(s['data'])
        lines.append(json.dumps({'round_seg_index':i,'mono_ns':s['mono_ns'],'rel_ns':s['mono_ns']-t_start,'global_off':s['off'],'slice_off':s['slice_off'],'len':s['len'],'cumulative':cum+s['len'],'sha256':hashlib.sha256(s['data']).hexdigest(),'phase':ph,'data_b64':base64.b64encode(s['data']).decode()},ensure_ascii=False))
        cum+=s['len']
    (rd/'uart_read_segments.jsonl').write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
    for ph,data in phase_bytes.items(): (rd/f'uart_{ph}.bin').write_bytes(bytes(data))
    return {'segs':segs,'bytes':bytes(allb),'phases':{k:bytes(v) for k,v in phase_bytes.items()}}
def save_serial_excerpt(rd,mark):
    txt=serial_since(mark); lines=[redact_macs(l) for l in txt.splitlines()]
    (rd/'serial_excerpt.log').write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
    return lines
def analyze_serial_notify_events(lines):
    data_notify=[]; off_idx=None; on_idx=None
    for i,l in enumerate(lines):
        if 'data TX subscribe off' in l and off_idx is None: off_idx=i
        if 'data TX subscribe on' in l: on_idx=i
        if 'GATT procedure initiated: notify' in l:
            look=' '.join(lines[i:i+3])
            if 'att_handle=5' in look:
                m=re.search(r'I \((\d+)\)',l)
                data_notify.append({'line_index':i,'device_ms':int(m.group(1)) if m else None,'line':l})
    return {'data_notify':data_notify,'off_line_index':off_idx,'on_line_index':on_idx,
            'count_before_off':len([x for x in data_notify if off_idx is None or x['line_index']<off_idx]),
            'count_between_off_on':len([x for x in data_notify if off_idx is not None and on_idx is not None and off_idx<x['line_index']<on_idx]),
            'count_after_on':len([x for x in data_notify if on_idx is not None and x['line_index']>on_idx])}
def analyze_queued_old(notifs,p,pre_len):
    old_after=b''.join(x['data'] for x in notifs)
    blocks=[]; off=pre_len
    for i in range(0,len(old_after),256):
        blk=old_after[i:i+256]
        found=p.find(blk,off)
        blocks.append({'concat_offset':i,'len':len(blk),'sha256':sha256(blk),'found_at':found,'gap_from_prev':(found-off if found>=0 else None)})
        if found<0: return {'ok':False,'blocks':blocks,'bytes_len':len(old_after),'note':'block not found in remaining payload'}
        off=found+len(blk)
    return {'ok':True,'blocks':blocks,'bytes_len':len(old_after),'last_end':off}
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
        serial_mark=serial_size(); c=await open_diag('initial'); await check_identity(c,EVCTL)
        st=await c.v1('device.status',{},timeout=15); sd=st.get('data') or {}; ble=(sd.get('ble') or {})
        seg=serial_since(serial_mark); policy=[redact_macs(l) for l in seg.splitlines() if 'conn params policy' in l or 'central connected' in l or 'data TX subscribe' in l]
        EVCTL.add(event='ble_connection',ble_mtu=ble.get('mtu'),ble_connected=ble.get('connected'),uptime_ms=sd.get('uptime_ms'),reset_reason=sd.get('reset_reason'),subscription_generation=c.subscription_generation,conn_gen=c.conn_gen,policy_lines=policy)
        tbc=await tb_credentials_precheck(); EVCTL.add(**tbc)
        if not tbc['ok']: raise RuntimeError('TB credential recovery precheck failed')
        pc=DiagMqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='r11ccr01')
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
        EVCTL.add(event='pre_test_drain',ble_len=len(pre_ble_bytes),ble_buf_len=len(pre_ble_buf),ble_raw_count=pre_ble_seq,mq_up_count=len(pre_up),uart_len=len(pre_u),uart_capture_errors=cap.errors_copy())
        if len(pre_ble_bytes) or len(pre_ble_buf) or len(pre_up) or len(pre_u): raise RuntimeError(f'pre-test residual ble={len(pre_ble_bytes)} buf={len(pre_ble_buf)} mq_up={len(pre_up)} uart={len(pre_u)}')
        await set_routes_ble(c,0,0,3,'R11_C_CR01_route0_0_3',EVCTL); await asyncio.sleep(0.15)
        results_all={}
        # helper for sub-off scenarios
        async def cr01_sub(after_prefix,tr):
            name='CR01_SUB_OFF_'+('AFTER_PREFIX' if after_prefix else 'IMMEDIATE'); scen_dir=RAW/('sub_prefix' if after_prefix else 'sub_immediate')
            rd=scen_dir/f'trial{tr}'; rd.mkdir(parents=True,exist_ok=True)
            p=make_payload(4096,f'R11|C|CR01|{"PREF" if after_prefix else "IMM"}|T{tr}|',seed=f'r11ccr01-{after_prefix}-{tr}')
            p2=make_payload(128,f'R11|C|CR01NEW|{"PREF" if after_prefix else "IMM"}|T{tr}|',seed=f'r11ccr01new-{after_prefix}-{tr}')
            ble_start=len(c.raw_notifs); mq_start=len(pc.snapshot()); u_start=cap.total_len(); serial_trial_mark=serial_size(); t0=time.monotonic_ns()
            info=pc.client.publish(DOWN_TOPIC,p,qos=1,retain=False); pub_rc=info.rc if hasattr(info,'rc') else None
            if after_prefix:
                wait_dl=time.monotonic_ns()+2_000_000_000
                while time.monotonic_ns()<wait_dl:
                    b=b''.join(x['data'] for x in c.raw_notifs[ble_start:])
                    if len(b)>=256: break
                    await asyncio.sleep(0.001)
            t_unsub_req=time.monotonic_ns(); pre_bytes=b''.join(x['data'] for x in c.raw_notifs[ble_start:])
            serial_off_mark=serial_size(); sub_before=c.subscription_generation
            await c.cli.stop_notify(DATA_TX); c.subscription_generation+=1; gen_unsub=c.subscription_generation
            ev_off=await wait_serial_event(serial_off_mark,'data TX subscribe off',3.0); ev_off['label']=f'CR01SUB_off{tr}'; EVCTL.add(event='device_sub_event',**ev_off)
            await asyncio.to_thread(info.wait_for_publish,3)
            await asyncio.sleep(0.25); t_during_end=time.monotonic_ns()
            await asyncio.sleep(0.15); t_before_resub=time.monotonic_ns()
            serial_on_mark=serial_size(); c.subscription_generation+=1; gen_resub=c.subscription_generation
            await c.cli.start_notify(DATA_TX,c._on_data)
            ev_on=await wait_serial_event(serial_on_mark,'data TX subscribe on',3.0); ev_on['label']=f'CR01SUB_on{tr}'; EVCTL.add(event='device_sub_event',**ev_on)
            await asyncio.sleep(0.6); t_early_end=time.monotonic_ns()
            await asyncio.sleep(0.6); t_quiet_end=time.monotonic_ns()
            # wait old UART full 4096 (fanout continues independent of BLE subscription)
            old_u_wait_dl=time.monotonic_ns()+8_000_000_000; old_u=b''
            while time.monotonic_ns()<old_u_wait_dl:
                old_u,_=cap.slice_from(u_start)
                if len(old_u)>=len(p): break
                await asyncio.sleep(0.002)
            t_old_u_done=time.monotonic_ns()
            # new marker to both UART and BLE
            t_new=time.monotonic_ns(); p2_mid=pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
            wait_dl=time.monotonic_ns()+4_000_000_000; new_ble=b''; new_u=b''
            while time.monotonic_ns()<wait_dl:
                res=bytearray()
                for x in c.raw_notifs[ble_start:]:
                    if x['mono_ns']>=t_new: res.extend(x['data'])
                new_ble=bytes(res)
                uall,u_tmp=cap.slice_from(u_start)
                # UART bytes after old full? compute suffix after t_new via segments
                resu=bytearray()
                for s in cap.slice_segs(u_start,u_tmp):
                    if s['mono_ns']>=t_new: resu.extend(s['data'])
                new_u=bytes(resu)
                if len(new_ble)>=128 and len(new_u)>=128: break
                await asyncio.sleep(0.001)
            await asyncio.sleep(0.2); t_tail_end=time.monotonic_ns()
            for _ in range(25):
                sp=analyze_serial_notify_events([redact_macs(l) for l in serial_since(serial_trial_mark).splitlines()])
                if sp['count_after_on']>=1: break
                await asyncio.sleep(0.02)
            ble_buf=c.take_data(); ble_end=len(c.raw_notifs); mq_end=len(pc.snapshot()); u_end_total=cap.total_len()
            ble_round=list(c.raw_notifs[ble_start:ble_end])
            u_saved=save_uart_phases(rd,cap,u_start,u_end_total,t0,[('before_switch',t0,t_unsub_req),('during_unsub',t_unsub_req,t_before_resub),('resub_early',t_before_resub,t_early_end),('resub_quiet',t_early_end,t_quiet_end),('old_done_to_new',t_quiet_end,t_new),('new_marker',t_new,None)])
            cuts=[('pre_unsub',t0,t_unsub_req),('during_unsub',t_unsub_req,t_before_resub),('resub_early',t_before_resub,t_early_end),('resub_quiet',t_early_end,t_quiet_end),('old_done_to_new',t_quiet_end,t_new),('new_marker',t_new,None)]
            ble_saved=save_ble_phases(rd,ble_round,t0,cuts)
            (rd/'sent_old.bin').write_bytes(p); (rd/'sent_new.bin').write_bytes(p2)
            (rd/'ble_received.bin').write_bytes(ble_saved['bytes']); (rd/'ble_buffer.bin').write_bytes(ble_buf); (rd/'uart_received.bin').write_bytes(u_saved['bytes'])
            serial_lines=save_serial_excerpt(rd,serial_trial_mark); serial_parsed=analyze_serial_notify_events(serial_lines)
            (rd/'serial_events_parsed.json').write_text(json.dumps(serial_parsed,ensure_ascii=False,indent=1),encoding='utf-8')
            pre_prefix=prefix_info(pre_bytes,p)
            old_before_new=[x for x in ble_round if x['mono_ns']<t_new]
            early_old=[x for x in old_before_new if x['mono_ns']>=t_unsub_req]
            early_bytes=b''.join(x['data'] for x in early_old)
            old_analysis=analyze_queued_old(early_old,p,len(pre_bytes))
            quiet_bytes=ble_saved['phases'].get('resub_quiet',b'')
            new_after=[x for x in ble_round if x['mono_ns']>=t_new]; new_after_bytes=b''.join(x['data'] for x in new_after)
            new_ble_info=analyze_pair(p2,new_after_bytes)
            # UART old bytes before t_new and new bytes after
            u_pre_new=bytearray(); u_after_new=bytearray()
            for s in cap.slice_segs(u_start,u_end_total):
                if s['mono_ns']<t_new: u_pre_new.extend(s['data'])
                else: u_after_new.extend(s['data'])
            old_u_info=analyze_pair(p,bytes(u_pre_new)); new_u_info=analyze_pair(p2,bytes(u_after_new))
            host_new_notify_count=len(new_after)
            device_no_old_after_on=bool(serial_parsed['on_line_index'] is not None and serial_parsed['count_after_on']==host_new_notify_count)
            backlog=bool(len(pre_bytes)<len(p))
            ok=bool(backlog and pre_prefix['is_prefix'] and old_analysis['ok'] and len(quiet_bytes)==0 and new_ble_info['length_equal'] and new_ble_info['first_diff'] is None and old_u_info['length_equal'] and old_u_info['first_diff'] is None and new_u_info['length_equal'] and new_u_info['first_diff'] is None and ev_off.get('found') and ev_on.get('found') and device_no_old_after_on and len(cap.errors_copy())==0 and ble_buf==b''.join(x['data'] for x in ble_round))
            rec={'event':'cr01_sub_off','scenario':name,'trial':tr,'ok':ok,'after_prefix':after_prefix,'backlog_established':backlog,'covered':backlog,'route':[0,0,3],
                 't_start_ns':t0,'t_unsub_req_ns':t_unsub_req,'t_during_end_ns':t_during_end,'t_before_resub_ns':t_before_resub,'t_early_end_ns':t_early_end,'t_quiet_end_ns':t_quiet_end,'t_old_uart_done_ns':t_old_u_done,'t_new_marker_ns':t_new,'t_tail_end_ns':t_tail_end,
                 'old_payload_len':len(p),'old_payload_sha256':sha256(p),'new_payload_len':len(p2),'new_payload_sha256':sha256(p2),'pub_rc':pub_rc,'pub_mid_old':getattr(info,'mid',None),'pub_mid_new':p2_mid,
                 'sub_gen_before':sub_before,'sub_gen_unsub':gen_unsub,'sub_gen_resub':gen_resub,
                 'pre_unsub_ble_len':len(pre_bytes),'pre_unsub_ble_sha256':sha256(pre_bytes),'pre_unsub_prefix':pre_prefix,
                 'queued_old_analysis':old_analysis,'queued_old_bytes_len':len(early_bytes),'queued_old_bytes_sha256':sha256(early_bytes),
                 'ble_phases':{k:{'len':len(v),'sha256':sha256(v)} for k,v in ble_saved['phases'].items()},'uart_phases':{k:{'len':len(v),'sha256':sha256(v)} for k,v in u_saved['phases'].items()},
                 'resub_early_len':len(ble_saved['phases'].get('resub_early',b'')),'resub_early_host_notify_count':len(early_old),'resub_quiet_len':len(quiet_bytes),'resub_quiet_sha256':sha256(quiet_bytes),
                 'new_ble_len':len(new_after_bytes),'new_ble_sha256':sha256(new_after_bytes),'new_ble_compare':new_ble_info,'new_ble_host_notify_count':host_new_notify_count,
                 'old_uart_len':len(u_pre_new),'old_uart_sha256':sha256(bytes(u_pre_new)),'old_uart_compare':old_u_info,'new_uart_len':len(u_after_new),'new_uart_sha256':sha256(bytes(u_after_new)),'new_uart_compare':new_u_info,
                 'device_serial_notify_counts':{k:serial_parsed[k] for k in ('count_before_off','count_between_off_on','count_after_on','off_line_index','on_line_index')},'device_no_old_notify_after_on':device_no_old_after_on,
                 'device_off_event':ev_off,'device_on_event':ev_on,'uart_capture_errors':cap.errors_copy(),'ble_callback_equals_buffer':bool(ble_buf==b''.join(x['data'] for x in ble_round)),'raw_dir':str(rd)}
            (rd/'round_record.json').write_text(json.dumps(rec,ensure_ascii=False,indent=1),encoding='utf-8')
            EV.add(**rec)
            print(name,'T',tr,'ok',ok,'pre',len(pre_bytes),'queued',len(early_bytes),'quiet',len(quiet_bytes),'newB',len(new_after_bytes),new_ble_info['first_diff'],'oldU',len(u_pre_new),old_u_info['first_diff'],'newU',len(u_after_new),new_u_info['first_diff'],'devNotify before/off/on',serial_parsed['count_before_off'],serial_parsed['count_between_off_on'],serial_parsed['count_after_on'],'hostNew',host_new_notify_count,flush=True)
            return rec
        # For sub-off scenarios, use single persistent session c
        for after_prefix,sname,scen_dir in [(False,'CR01_SUB_OFF_IMMEDIATE',RAW/'sub_immediate'),(True,'CR01_SUB_OFF_AFTER_PREFIX',RAW/'sub_prefix')]:
            recs=[]; results_all[sname]=recs
            for tr in range(3):
                if failed: break
                # late check before trial using persistent capture/raw/mqtt
                if tr>0:
                    await asyncio.sleep(0.05)
                    prev=recs[-1]; rd_prev=Path(prev['raw_dir'])
                    ble_late=c.raw_notifs[prev['_ble_end']:]; ble_late_buf=c.take_data(); u_late,_=cap.slice_from(prev['_u_end']); mq_late=[m for m in pc.snapshot()[prev['_mq_end']:] if m['topic']==UP_TOPIC]
                    if ble_late or ble_late_buf or u_late or mq_late:
                        lrec={'event':'late_between_rounds_failure','previous_scenario':sname,'previous_trial':tr-1,'ble_late_len':len(ble_late),'ble_late_buf_len':len(ble_late_buf),'uart_late_len':len(u_late),'mqtt_up_late':len(mq_late),'raw_dir':str(rd_prev)}
                        EV.add(**lrec); EVCTL.add(event='late_between_rounds_failure',record=lrec); failed=lrec; break
                rec=await cr01_sub(after_prefix,tr); recs.append(rec)
                rec['_ble_end']=len(c.raw_notifs); rec['_mq_end']=len(pc.snapshot()); rec['_u_end']=cap.total_len()
                if not rec['ok']:
                    failed=rec; EV.add(event='first_failure',scenario=sname,trial=tr,record=rec); break
            if failed: break
        # disconnect/reconnect fanout scenario
        if failed is None:
            sname='CR01_DISCONNECT_FANOUT'; recs=[]; results_all[sname]=recs; scen_dir=RAW/'disconnect'
            try: await c.close()
            except Exception: pass
            c=None
            late_prev=None
            for tr in range(3):
                if failed: break
                c_old=await open_diag(f'cr01disc_old_t{tr}')
                try:
                    await check_identity(c_old,EVCTL)
                    if late_prev is not None:
                        u_late,_=cap.slice_from(late_prev['u_end']); mq_late=[m for m in pc.snapshot()[late_prev['mq_end']:] if m['topic']==UP_TOPIC]
                        if len(u_late) or len(mq_late):
                            lrec={'event':'late_between_rounds_failure','previous_scenario':sname,'previous_trial':late_prev['trial'],'uart_len':len(u_late),'uart_sha256':sha256(u_late),'mqtt_up_count':len(mq_late),'raw_dir':str(late_prev['rd'])}
                            EV.add(**lrec); EVCTL.add(event='late_between_rounds_failure',record=lrec); failed=lrec; break
                    rd=scen_dir/f'trial{tr}'; rd.mkdir(parents=True,exist_ok=True)
                    p=make_payload(4096,f'R11|C|CR01DISC|T{tr}|',seed=f'r11ccr01d-{tr}')
                    p2=make_payload(128,f'R11|C|CR01DISCNEW|T{tr}|',seed=f'r11ccr01dnew-{tr}')
                    mq_start=len(pc.snapshot()); u_start=cap.total_len(); serial_trial_mark=serial_size(); t0=time.monotonic_ns()
                    old_ble_start=len(c_old.raw_notifs)
                    info=pc.client.publish(DOWN_TOPIC,p,qos=1,retain=False)
                    wait_dl=time.monotonic_ns()+2_000_000_000
                    while time.monotonic_ns()<wait_dl:
                        b=b''.join(x['data'] for x in c_old.raw_notifs[old_ble_start:])
                        if len(b)>=256: break
                        await asyncio.sleep(0.001)
                    t_disc_req=time.monotonic_ns(); pre_bytes=b''.join(x['data'] for x in c_old.raw_notifs[old_ble_start:])
                    serial_disc_mark=serial_size()
                    try: await c_old.close()
                    except Exception: pass
                    old_notifs=list(c_old.raw_notifs[old_ble_start:])
                    ev_off=await wait_serial_event(serial_disc_mark,'data TX subscribe off',3.0); ev_off['label']=f'CR01DISC_off{tr}'; EVCTL.add(event='device_sub_event',**ev_off)
                    ev_disc=await wait_serial_event(serial_disc_mark,'central disconnected',3.0); ev_disc['label']=f'CR01DISC_disconnect{tr}'; EVCTL.add(event='device_ble_event',**ev_disc)
                    await asyncio.to_thread(info.wait_for_publish,3)
                    await asyncio.sleep(0.6)
                    serial_conn_mark=serial_size(); c_new=await open_diag(f'cr01disc_new_t{tr}')
                    try:
                        await check_identity(c_new,EVCTL)
                        ev_conn=await wait_serial_event(serial_conn_mark,'central connected',3.0); ev_conn['label']=f'CR01DISC_connect{tr}'; EVCTL.add(event='device_ble_event',**ev_conn)
                        ev_on=await wait_serial_event(serial_conn_mark,'data TX subscribe on',3.0); ev_on['label']=f'CR01DISC_on{tr}'; EVCTL.add(event='device_sub_event',**ev_on)
                        await asyncio.sleep(0.5); t_post_reconnect=time.monotonic_ns()
                        new_old_after=b''.join(x['data'] for x in c_new.raw_notifs); new_old_after_buf=c_new.take_data()
                        await asyncio.sleep(0.5); t_post_quiet=time.monotonic_ns()
                        new_old_quiet=b''.join(x['data'] for x in c_new.raw_notifs); new_old_quiet_buf=c_new.take_data()
                        # wait UART old full 4096
                        old_u_wait_dl=time.monotonic_ns()+8_000_000_000; old_u=b''
                        while time.monotonic_ns()<old_u_wait_dl:
                            old_u,_=cap.slice_from(u_start)
                            if len(old_u)>=len(p): break
                            await asyncio.sleep(0.002)
                        t_old_u_done=time.monotonic_ns()
                        t_new=time.monotonic_ns(); p2_mid=pc.publish(DOWN_TOPIC,p2,qos=1,timeout=5)
                        wait_dl=time.monotonic_ns()+4_000_000_000; new_ble=b''; new_u=b''
                        while time.monotonic_ns()<wait_dl:
                            res=bytearray()
                            for x in c_new.raw_notifs:
                                if x['mono_ns']>=t_new: res.extend(x['data'])
                            new_ble=bytes(res)
                            uall,u_tmp=cap.slice_from(u_start); resu=bytearray()
                            for s in cap.slice_segs(u_start,u_tmp):
                                if s['mono_ns']>=t_new: resu.extend(s['data'])
                            new_u=bytes(resu)
                            if len(new_ble)>=128 and len(new_u)>=128: break
                            await asyncio.sleep(0.001)
                        await asyncio.sleep(0.2); t_tail_end=time.monotonic_ns()
                        ble_buf=c_new.take_data(); ble_new_end=len(c_new.raw_notifs); mq_end=len(pc.snapshot()); u_end_total=cap.total_len()
                        old_ble_round=list(old_notifs); new_round=list(c_new.raw_notifs[:ble_new_end])
                        cuts_old=[('pre_disconnect',t0,t_disc_req),('post_disconnect',t_disc_req,None)]
                        cuts_new=[('post_reconnect',t_post_reconnect,t_new),('new_marker',t_new,None)]
                        old_saved=save_ble_phases(rd,old_ble_round,t0,cuts_old,jsonl_name='ble_old_notifications.jsonl',prefix='ble_old')
                        new_saved=save_ble_phases(rd,new_round,t0,cuts_new,jsonl_name='ble_new_notifications.jsonl',prefix='ble_new')
                        u_saved=save_uart_phases(rd,cap,u_start,u_end_total,t0,[('before_disconnect',t0,t_disc_req),('during_disconnect',t_disc_req,t_post_reconnect),('after_reconnect',t_post_reconnect,t_new),('new_marker',t_new,None)])
                        (rd/'sent_old.bin').write_bytes(p); (rd/'sent_new.bin').write_bytes(p2)
                        (rd/'ble_received.bin').write_bytes(old_saved['bytes']+new_saved['bytes']); (rd/'ble_buffer.bin').write_bytes(ble_buf)
                        serial_lines=save_serial_excerpt(rd,serial_trial_mark); serial_parsed=analyze_serial_notify_events(serial_lines)
                        (rd/'serial_events_parsed.json').write_text(json.dumps(serial_parsed,ensure_ascii=False,indent=1),encoding='utf-8')
                        pre_prefix=prefix_info(pre_bytes,p); new_ble_info=analyze_pair(p2,new_ble)
                        new_before_new=b''.join(x['data'] for x in new_round if x['mono_ns']<t_new)
                        u_pre_new=bytearray(); u_after_new=bytearray()
                        for s in cap.slice_segs(u_start,u_end_total):
                            if s['mono_ns']<t_new: u_pre_new.extend(s['data'])
                            else: u_after_new.extend(s['data'])
                        old_u_info=analyze_pair(p,bytes(u_pre_new)); new_u_info=analyze_pair(p2,bytes(u_after_new))
                        backlog=bool(len(pre_bytes)>=253 and len(pre_bytes)<len(p))
                        ok=bool(backlog and pre_prefix['is_prefix'] and len(new_old_after)==0 and len(new_old_after_buf)==0 and len(new_old_quiet)==0 and len(new_old_quiet_buf)==0 and len(new_before_new)==0 and new_ble_info['length_equal'] and new_ble_info['first_diff'] is None and old_u_info['length_equal'] and old_u_info['first_diff'] is None and new_u_info['length_equal'] and new_u_info['first_diff'] is None and ev_off.get('found') and ev_disc.get('found') and ev_conn.get('found') and ev_on.get('found') and len(cap.errors_copy())==0)
                        rec={'event':'cr01_disconnect_fanout','scenario':sname,'trial':tr,'ok':ok,'backlog_established':backlog,'covered':backlog,'route':[0,0,3],
                             't_start_ns':t0,'t_disconnect_req_ns':t_disc_req,'t_post_reconnect_ns':t_post_reconnect,'t_post_quiet_ns':t_post_quiet,'t_old_uart_done_ns':t_old_u_done,'t_new_marker_ns':t_new,'t_tail_end_ns':t_tail_end,
                             'old_payload_len':len(p),'old_payload_sha256':sha256(p),'new_payload_len':len(p2),'new_payload_sha256':sha256(p2),'pub_mid_old':getattr(info,'mid',None),'pub_mid_new':p2_mid,
                             'old_session_conn_gen':c_old.conn_gen,'new_session_conn_gen':c_new.conn_gen,
                             'pre_disconnect_ble_len':len(pre_bytes),'pre_disconnect_ble_sha256':sha256(pre_bytes),'pre_disconnect_prefix':pre_prefix,
                             'old_ble_phases':{k:{'len':len(v),'sha256':sha256(v)} for k,v in old_saved['phases'].items()},'new_ble_phases':{k:{'len':len(v),'sha256':sha256(v)} for k,v in new_saved['phases'].items()},'uart_phases':{k:{'len':len(v),'sha256':sha256(v)} for k,v in u_saved['phases'].items()},
                             'old_after_reconnect_len':len(new_old_after),'old_after_reconnect_buf_len':len(new_old_after_buf),'old_after_reconnect_sha256':sha256(new_old_after),
                             'old_quiet_len':len(new_old_quiet),'old_quiet_buf_len':len(new_old_quiet_buf),'old_quiet_sha256':sha256(new_old_quiet),
                             'new_before_marker_len':len(new_before_new),'new_ble_len':len(new_ble),'new_ble_sha256':sha256(new_ble),'new_ble_compare':new_ble_info,
                             'old_uart_len':len(u_pre_new),'old_uart_sha256':sha256(bytes(u_pre_new)),'old_uart_compare':old_u_info,'new_uart_len':len(u_after_new),'new_uart_sha256':sha256(bytes(u_after_new)),'new_uart_compare':new_u_info,
                             'device_events':{'sub_off':ev_off,'disconnect':ev_disc,'connect':ev_conn,'sub_on':ev_on},'device_serial_notify_counts':{k:serial_parsed[k] for k in ('count_before_off','count_between_off_on','count_after_on','off_line_index','on_line_index')},'uart_capture_errors':cap.errors_copy(),'raw_dir':str(rd)}
                        (rd/'round_record.json').write_text(json.dumps(rec,ensure_ascii=False,indent=1),encoding='utf-8')
                        EV.add(**rec); recs.append(rec)
                        print(sname,'T',tr,'ok',ok,'pre',len(pre_bytes),'oldAfter',len(new_old_after),len(new_old_after_buf),'oldQuiet',len(new_old_quiet),len(new_old_quiet_buf),'newB',len(new_ble),new_ble_info['first_diff'],'oldU',len(u_pre_new),old_u_info['first_diff'],'newU',len(u_after_new),new_u_info['first_diff'],'events',ev_off.get('found'),ev_disc.get('found'),ev_conn.get('found'),ev_on.get('found'),flush=True)
                        if not ok:
                            failed=rec; EV.add(event='first_failure',scenario=sname,trial=tr,record=rec); break
                        late_prev={'trial':tr,'u_end':u_end_total,'mq_end':mq_end,'rd':rd}
                    finally:
                        try: await c_new.close()
                        except Exception: pass
                finally:
                    try: await c_old.close()
                    except Exception: pass
                await asyncio.sleep(0.2)
        overall=bool(failed is None)
        # strip internal keys from result files? keep records as is; internal keys were added after EV.write and round_record not include
        EVCTL.add(event='summary',phase='C_CR01_round11',overall_ok=overall,failed=failed is not None,note='CR01 fanout route 0/0/3: immediate cancel, prefix cancel, disconnect/reconnect each 3 trials; UART old 4096 exact; BLE old queued distinguished from resend by device serial notify counts; new 128 B BLE+UART exact; raw drain windows saved.')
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
