import asyncio, sys, json, time, hashlib, base64, re, os, threading, traceback, urllib.request, random, string
from pathlib import Path
from bleak import BleakClient
sys.path.insert(0, '/tmp/dp07-r01-device-20261221')
from dp07a_lib import *

ROOT=Path('/tmp/dp07-r01-device-20261221'); EV=Evidence(str(ROOT/'evidence/r01_device_rounds.jsonl'), reset=True)
EVCTL=Evidence(str(ROOT/'evidence/r01_device_control.jsonl'), reset=True)
RAW=ROOT/'evidence/r01_raw'; RAW.mkdir(parents=True, exist_ok=True)
BASE=json.loads((ROOT/'state/baseline.json').read_text())
ROUTE_BASE={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}
NET_KEYS=['net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2']
MQ_KEYS=['mqtt_backend','mqtt_host','mqtt_port','mqtt_use_tls','mqtt_token_set']
BOOT_RE=re.compile(r'rst:0x|ESP-ROM:esp32|app_init: App version:|boot: Loaded app from partition')
RUNTIME_KEYS=['runtime_available','baudrate','data_bits','stop_bits','parity','frame','rx_pin','tx_pin','active','driver_installed','rx_sequence','tx_sequence','last_bytes_sent','last_send_at_ms','last_apply_error','last_tx_encoding','last_tx_preview']

def redact_macs(s):
    s=re.sub(r'(?i)(?<![0-9a-f])([0-9a-f]{2}:){5}[0-9a-f]{2}(?![0-9a-f])','<mac>',s)
    s=re.sub(r'(?i)iothub-[0-9a-f]{12}','iothub-<mac>',s)
    return s
def jwrite(path,obj):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=1),encoding='utf-8')
class DiagBleClient(BleClient):
    def __init__(self,cli,address):
        super().__init__(cli,address); self.raw_notifs=[]; self.conn_gen=0
    def _on_data(self,_c,data):
        t=time.monotonic_ns(); b=bytes(data)
        self.raw_notifs.append({'seq':len(self.raw_notifs),'mono_ns':t,'len':len(b),'data':b,'sub_gen':self.subscription_generation,'conn_gen':self.conn_gen})
        super()._on_data(_c,data)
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
    iv=[{'start':s,'end':e,'len':e-s,'a_hex':a[s:e].hex(),'b_hex':b[s:e].hex()} for s,e in intervals]
    return {'a_len':len(a),'b_len':len(b),'length_equal':len(a)==len(b),'a_sha256':sha256(a),'b_sha256':sha256(b),'first_diff':first,'last_diff':last,'diff_byte_count':diff,'diff_intervals':iv}
def preview_text(payload):
    hexs='0<redacted>789ABCDEF'; out=[]; offset=0
    for value in payload:
        if 32<=value<=126 and value!=ord('\\'):
            if offset+1>=192: break
            out.append(chr(value)); offset+=1
        else:
            if offset+4>=192: break
            out.append('\\'); out.append('x'); out.append(hexs[(value>>4)&0xF]); out.append(hexs[value&0xF]); offset+=4
    return ''.join(out)
def measured_uart_write(uart,data):
    t0=time.monotonic_ns(); ret=uart.ser.write(data); t1=time.monotonic_ns(); uart.ser.flush(); t2=time.monotonic_ns()
    return {'type':'uart','t_before_ns':t0,'t_after_write_ns':t1,'t_after_flush_ns':t2,'input_len':len(data),'return_len':ret,'actual_write_len':ret}

RPC_SEQ=0
async def tb_runtime_query(label):
    global RPC_SEQ; RPC_SEQ+=1; rid=f'r01-tb-{int(time.time()*1000)}-{RPC_SEQ}'
    payload={'method':'uart.runtime','params':{'id':rid,'version':'1.0','cmd':'uart.runtime','args':{}}}
    uuid=env('IOTHUB_TB_DEVICE_UUID',required=True); t0=time.monotonic_ns()
    st,b=await asyncio.to_thread(http_json,'POST',tb_base()+f'/api/rpc/twoway/{uuid}',body=payload,headers={**tb_headers(),'Content-Type':'application/json'},timeout=20)
    t1=time.monotonic_ns()
    resp_ok=bool(st==200 and isinstance(b,dict) and b.get('id')==rid and type(b.get('id')) is str and b.get('ok') is True and isinstance(b.get('data'),dict))
    return {'source':'tb','label':label,'request_start_ns':t0,'response_end_ns':t1,'http_status':st,'rpc_id':rid,'resp_ok':resp_ok,'response_masked':mask_net(b) if isinstance(b,dict) else str(b)[:300],'data':b.get('data') if isinstance(b,dict) else None}
async def ble_runtime_query(c,label):
    t0=time.monotonic_ns()
    try: r=await c.v1('uart.runtime',{},timeout=15); ok=bool(r.get('ok') and isinstance(r.get('data'),dict))
    except Exception as e: r={'error':f'{type(e).__name__}: {e}'}; ok=False
    t1=time.monotonic_ns()
    return {'source':'ble','label':label,'request_start_ns':t0,'response_end_ns':t1,'resp_ok':ok,'response_masked':mask(r),'data':r.get('data') if ok else None}
def compare_runtime(a,b):
    if not a or not b: return {'equal':False,'missing':True}
    keys=sorted(set(a.keys())|set(b.keys())); diff={}
    for k in keys:
        if a.get(k)!=b.get(k): diff[k]={'ble':a.get(k),'tb':b.get(k)}
    return {'equal':len(diff)==0,'diff':diff}
def rt_tuple(d):
    if not isinstance(d,dict): return None
    return (d.get('last_bytes_sent'),d.get('last_tx_encoding'),d.get('last_tx_preview'))
def rt_core(d,keys=('rx_sequence','tx_sequence','last_bytes_sent','last_send_at_ms','last_tx_encoding','last_tx_preview')):
    return {k:(d or {}).get(k) for k in keys}
def get_rt(resp):
    return resp.get('data') or {}
def tb_telemetry_once():
    uuid=env('IOTHUB_TB_DEVICE_UUID',required=True); t0=time.time()
    req=urllib.request.Request(tb_base()+f'/api/plugins/telemetry/DEVICE/{uuid}/values/timeseries',headers={'X-Authorization':'ApiKey '+env('IOTHUB_TB_API_KEY',required=True),'Accept':'application/json'})
    with urllib.request.urlopen(req,timeout=12) as r: status=r.status; data=json.load(r)
    latest=None; points=0
    for vals in (data or {}).values():
        if not isinstance(vals,list): continue
        for v in vals:
            if isinstance(v,dict) and 'ts' in v:
                points+=1; ts=int(v.get('ts',0)); latest=ts if latest is None or ts>latest else latest
    if latest is None: raise RuntimeError('no telemetry timestamps')
    return {'http_status':status,'latest_ts_ms':latest,'age_s':round(time.time()-latest/1000.0,2),'points':points,'query_elapsed_ms':round((time.time()-t0)*1000,1)}
def save_ble_raw(rd,notifs,t0,phase='all'):
    lines=[]
    for i,x in enumerate(notifs):
        lines.append(json.dumps({'index':i,'seq':x['seq'],'mono_ns':x['mono_ns'],'rel_ns':x['mono_ns']-t0,'len':x['len'],'sha256':hashlib.sha256(x['data']).hexdigest(),'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen'],'data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False))
    (rd/'ble_notifications.jsonl').write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
def save_uart_segs(rd,cap,start,end):
    segs=cap.slice_segs(start,end); lines=[]
    for i,s in enumerate(segs):
        lines.append(json.dumps({'index':i,'mono_ns':s['mono_ns'],'len':s['len'],'off':s['off'],'slice_off':s['slice_off'],'sha256':hashlib.sha256(s['data']).hexdigest(),'data_b64':base64.b64encode(s['data']).decode()},ensure_ascii=False))
    (rd/'uart_read_segments.jsonl').write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
    return segs
async def configure_route(c,route,label):
    u,b,m=route; r=await c.v1('config.set',{'patch':{'data_route_uart1':u,'data_route_ble':b,'data_route_mqtt':m}},timeout=20)
    g=await c.v1('config.get',{'domains':['datapipe']},timeout=15); dp=(g.get('data') or {}).get('datapipe') or {}
    want={'data_route_uart1':u,'data_route_ble':b,'data_route_mqtt':m}; excl=bool((m&1) and not (b&1))
    ok=bool(r.get('ok') and (dp.get('saved') or {})==want and (dp.get('effective') or {})==want and dp.get('loopback') is False and dp.get('mqtt_exclusive')==excl)
    EVCTL.add(event='route_set',label=label,want=want,response=mask(r),datapipe=dp,ok=ok)
    if not ok: raise RuntimeError(f'route set {label} failed: {mask(r)} {dp}')
    await asyncio.sleep(0.15); return dp

async def main():
    c=None; uart=None; cap=None; failed=None; current_stage='init'
    async def restore_route(reason):
        nonlocal c
        try:
            if c is None or not c.cli.is_connected: return
            g=await c.v1('config.get',{'domains':['datapipe']},timeout=15); dp=(g.get('data') or {}).get('datapipe') or {}
            if not all((dp.get('saved') or {}).get(k)==v for k,v in ROUTE_BASE.items()):
                r=await c.v1('config.set',{'patch':ROUTE_BASE},timeout=20); EVCTL.add(event='restore_route_set',reason=reason,response=mask(r),ok=bool(r.get('ok')))
                g=await c.v1('config.get',{'domains':['datapipe']},timeout=15); dp=(g.get('data') or {}).get('datapipe') or {}
            EVCTL.add(event='restore_route_readback',reason=reason,datapipe=dp,ok=bool((dp.get('saved') or {})==ROUTE_BASE and (dp.get('effective') or {})==ROUTE_BASE and dp.get('loopback') is False))
        except Exception as e:
            EVCTL.add(event='restore_route_error',reason=reason,error=f'{type(e).__name__}: {e}')
    try:
        # connect BLE / login / identity / preflight baseline and runtime counters
        addr=env('IOTHUB_BLE_ADDR',required=True); cli=BleakClient(addr,timeout=15); await cli.connect()
        c=DiagBleClient(cli,addr); c.conn_gen=1
        await cli.start_notify(CMD_TX,c._on_cmd); await cli.start_notify(DATA_TX,c._on_data); await asyncio.sleep(0.15); await c.login()
        await check_identity(c,EVCTL)
        st0=await c.v1('device.status',{},timeout=15); d0=st0.get('data') or {}
        cfg0=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20); dc0=cfg0.get('data') or {}
        ua0=dc0.get('uart') or {}; dp0=dc0.get('datapipe') or {}; mq0=dc0.get('mqtt') or {}; net0=dc0.get('network') or {}; rt0=await get_uart_runtime(c)
        bcfg=BASE['config']; bua=bcfg.get('uart') or {}; bmq=bcfg.get('mqtt') or {}; bnet=bcfg.get('network') or {}
        frame0,reason0=uart_matches_saved_active(ua0,rt0.get('active'),115200,8,'none',1,'8N1')
        pre_ok=bool(dp0.get('saved')==ROUTE_BASE and dp0.get('effective')==ROUTE_BASE and dp0.get('loopback') is False and ua0==bua and frame0 and rt0.get('runtime_available') and rt0.get('driver_installed') and all(mq0.get(k)==bmq.get(k) for k in MQ_KEYS) and (d0.get('mqtt') or {}).get('connected') is True and all(net0.get(k)==bnet.get(k) for k in NET_KEYS) and (d0.get('network') or {}).get('sta_connected') is True)
        EVCTL.add(event='preflight',uart=ua0,uart_runtime={k:rt0.get(k) for k in RUNTIME_KEYS},uart_frame_reason=reason0,routes=dp0,mqtt=mask_net(mq0),mqtt_connected=(d0.get('mqtt') or {}).get('connected'),network_match=all(net0.get(k)==bnet.get(k) for k in NET_KEYS),ok=pre_ok)
        if not pre_ok: raise RuntimeError('R-01 B-G preflight baseline mismatch')
        uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
        if int(uart.ser.baudrate)!=115200 or uart.ser.bytesize!=8 or uart.ser.parity!='N' or uart.ser.stopbits!=1: raise RuntimeError('host UART config mismatch')
        await asyncio.to_thread(uart.flush_input); cap=UartCapture(uart); cap.start(); await asyncio.sleep(0.2)
        pre_u,_=cap.slice_from(0)
        EVCTL.add(event='uart_capture_ready',baud=115200,pre_len=len(pre_u),pre_sha256=sha256(pre_u),errors=cap.errors_copy())
        if len(pre_u)!=0: raise RuntimeError(f'pre UART capture not empty: {len(pre_u)}')
        rt_start=get_rt(await ble_runtime_query(c,'init')) if False else rt0
        # ---------------- Stage B ----------------
        current_stage='B'; await c.login()
        b_snaps=[]; b_prev=None; b_ok=True
        for i in range(3):
            if i>0: await asyncio.sleep(1.0)
            u_start=cap.total_len()
            br=await ble_runtime_query(c,f'B{i}'); tr=await tb_runtime_query(f'B{i}')
            cmp=compare_runtime(br.get('data'),tr.get('data'))
            d=br.get('data') if br.get('resp_ok') else None
            core=rt_core(d); field_diff={} if not b_prev else {k:(b_prev.get(k),core.get(k)) for k in core if b_prev.get(k)!=core.get(k)}
            u_bytes,_=cap.slice_from(u_start)
            ok=bool(br.get('resp_ok') and tr.get('resp_ok') and cmp.get('equal') and field_diff=={} and len(u_bytes)==0 and d.get('rx_sequence')==rt0.get('rx_sequence') and d.get('tx_sequence')==rt0.get('tx_sequence'))
            rec={'event':'stageB_snapshot','index':i,'ble':{'resp_ok':br.get('resp_ok'),'response_masked':br.get('response_masked'),'core':core},'tb':{'resp_ok':tr.get('resp_ok'),'http_status':tr.get('http_status'),'response_masked':tr.get('response_masked')},'ble_tb_compare':cmp,'stable_vs_prev':field_diff=={},'field_diff':field_diff,'uart_unselected_len':len(u_bytes),'ok':ok}
            EV.add(**rec); b_snaps.append(rec); b_prev=core
            if not ok: b_ok=False; break
        rd=RAW/'stageB'; rd.mkdir(parents=True,exist_ok=True)
        jwrite(rd/'runtime_queries.json',b_snaps)
        EV.add(event='stageB_summary',ok=b_ok,snapshots=len(b_snaps),silence_counters=rt_core(b_snaps[-1]['ble']['core'] if b_snaps else {},keys=('rx_sequence','tx_sequence','last_bytes_sent','last_send_at_ms','last_tx_encoding','last_tx_preview')))
        if not b_ok: raise RuntimeError('Stage B failed')
        print('STAGE_B ok',b_ok,'snaps',len(b_snaps),'core',b_snaps[-1]['ble']['core'],flush=True)
        # ---------------- Stage C ----------------
        current_stage='C'; await c.login(); await configure_route(c,(2,0,0),'R01_C_UART2BLE')
        c_results=[]
        for size in [1,64,600,4096]:
            if size==1: p=b'\xa5'
            else: p=make_payload(size,f'R01|C|U2B|{size}|',seed=f'r01-c-u2b-{size}')
            rd=RAW/'stageC'/f'size_{size}'; rd.mkdir(parents=True,exist_ok=True)
            ble_start=len(c.raw_notifs); u_start=cap.total_len(); c.clear_data()
            before=await ble_runtime_query(c,f'C{size}_before'); bd=before.get('data') or {}
            t0=time.monotonic_ns(); wu=await asyncio.to_thread(measured_uart_write,uart,p)
            wait_dl=time.monotonic_ns()+5_000_000_000; ble_bytes=b''
            while time.monotonic_ns()<wait_dl:
                ble_bytes=b''.join(x['data'] for x in c.raw_notifs[ble_start:])
                if len(ble_bytes)>=len(p): break
                await asyncio.sleep(0.001)
            await asyncio.sleep(0.2); ble_buf=c.take_data(); ble_end=len(c.raw_notifs)
            ble_round=list(c.raw_notifs[ble_start:ble_end]); ble_bytes=b''.join(x['data'] for x in ble_round)
            an=analyze_pair(p,ble_bytes); tail=ble_bytes[len(p):] if len(ble_bytes)>len(p) else b''
            u_unsel,u_total=cap.slice_from(u_start)
            after=await ble_runtime_query(c,f'C{size}_after'); ad=after.get('data') or {}
            await asyncio.sleep(0.2); stable=await ble_runtime_query(c,f'C{size}_stable'); sd=stable.get('data') or {}
            rx_delta=(ad.get('rx_sequence',0)-bd.get('rx_sequence',0)) if isinstance(ad.get('rx_sequence'),int) and isinstance(bd.get('rx_sequence'),int) else None
            tx_delta=(ad.get('tx_sequence',0)-bd.get('tx_sequence',0)) if isinstance(ad.get('tx_sequence'),int) and isinstance(bd.get('tx_sequence'),int) else None
            last_unchanged=bool(rt_core(bd,keys=('last_bytes_sent','last_send_at_ms','last_tx_encoding','last_tx_preview'))==rt_core(ad,keys=('last_bytes_sent','last_send_at_ms','last_tx_encoding','last_tx_preview')))
            stable_ok=bool(rt_core(sd)==rt_core(ad))
            ok=bool(wu.get('actual_write_len')==len(p) and an['length_equal'] and an['first_diff'] is None and len(tail)==0 and len(u_unsel)==0 and ble_buf==ble_bytes and before.get('resp_ok') and after.get('resp_ok') and stable.get('resp_ok') and rx_delta is not None and rx_delta>=1 and tx_delta==0 and last_unchanged and stable_ok and len(cap.errors_copy())==0)
            (rd/'sent.bin').write_bytes(p); (rd/'ble_got.bin').write_bytes(ble_bytes); (rd/'ble_tail.bin').write_bytes(tail); (rd/'ble_buffer.bin').write_bytes(ble_buf); (rd/'unselected_uart.bin').write_bytes(u_unsel)
            save_ble_raw(rd,ble_round,t0); segs=save_uart_segs(rd,cap,u_start,u_total)
            rec={'event':'stageC_case','size':size,'sent_sha256':sha256(p),'write':wu,'target_len':len(ble_bytes),'target_sha256':sha256(ble_bytes),'target_compare':an,'tail_len':len(tail),'unselected_uart_len':len(u_unsel),'ble_callback_equals_buffer':bool(ble_buf==ble_bytes),'ble_notify_count':len(ble_round),'ble_notify_lens':[x['len'] for x in ble_round],'before_core':rt_core(bd),'after_core':rt_core(ad),'stable_core':rt_core(sd),'rx_sequence_delta':rx_delta,'tx_sequence_delta':tx_delta,'last_fields_unchanged':last_unchanged,'stable_ok':stable_ok,'uart_segment_count':len(segs),'ok':ok}
            jwrite(rd/'record.json',rec); EV.add(**rec); c_results.append(rec)
            print('STAGE_C size',size,'ok',ok,'ble',len(ble_bytes),'fd',an['first_diff'],'rxdelta',rx_delta,'txdelta',tx_delta,flush=True)
            if not ok: break
        # late check before next stage
        await asyncio.sleep(0.05); u_late,_=cap.slice_from(c_results[-1].get('_u_end',cap.total_len())) if False else (b'',0)
        c_ok=bool(len(c_results)==4 and all(x['ok'] for x in c_results))
        EV.add(event='stageC_summary',ok=c_ok,cases=[{'size':x['size'],'ok':x['ok'],'rx_delta':x['rx_sequence_delta'],'tx_delta':x['tx_sequence_delta'],'target_len':x['target_len']} for x in c_results])
        if not c_ok: raise RuntimeError('Stage C failed')
        # ---------------- Stage D ----------------
        current_stage='D'; await c.login(); await configure_route(c,(0,1,0),'R01_D_BLE2UART')
        d_results=[]
        # D1 forwarding BLE->UART (64B single write)
        p_fwd=make_payload(64,'R01|D|BLE2UART|',seed='r01-d-fwd64')
        rd=RAW/'stageD'/'forward64'; rd.mkdir(parents=True,exist_ok=True)
        ble_start=len(c.raw_notifs); u_start=cap.total_len(); c.clear_data()
        before=await ble_runtime_query(c,'D_fwd_before'); bd=before.get('data') or {}
        await c.cli.write_gatt_char(DATA_RX,p_fwd,response=True)
        wait_dl=time.monotonic_ns()+5_000_000_000; u_bytes=b''
        while time.monotonic_ns()<wait_dl:
            u_bytes,u_total=cap.slice_from(u_start)
            if len(u_bytes)>=len(p_fwd): break
            await asyncio.sleep(0.001)
        await asyncio.sleep(0.2); u_bytes,u_end=cap.slice_from(u_start); segs=save_uart_segs(rd,cap,u_start,u_end)
        an=analyze_pair(p_fwd,u_bytes); tail=u_bytes[len(p_fwd):] if len(u_bytes)>len(p_fwd) else b''
        ble_buf=c.take_data(); ble_round=list(c.raw_notifs[ble_start:]); ble_unsel=b''.join(x['data'] for x in ble_round)
        after=await ble_runtime_query(c,'D_fwd_after'); ad=after.get('data') or {}
        tx_delta=(ad.get('tx_sequence',0)-bd.get('tx_sequence',0)) if isinstance(ad.get('tx_sequence'),int) and isinstance(bd.get('tx_sequence'),int) else None
        rx_delta=(ad.get('rx_sequence',0)-bd.get('rx_sequence',0)) if isinstance(ad.get('rx_sequence'),int) and isinstance(bd.get('rx_sequence'),int) else None
        exp_prev=preview_text(p_fwd)
        ok=bool(an['length_equal'] and an['first_diff'] is None and len(tail)==0 and len(ble_unsel)==0 and tx_delta==1 and rx_delta==0 and ad.get('last_bytes_sent')==len(p_fwd) and ad.get('last_tx_encoding')=='plain' and ad.get('last_tx_preview')==exp_prev and ad.get('last_send_at_ms',0)>=bd.get('last_send_at_ms',0))
        (rd/'sent.bin').write_bytes(p_fwd); (rd/'uart_got.bin').write_bytes(u_bytes); (rd/'uart_tail.bin').write_bytes(tail); (rd/'ble_unselected.bin').write_bytes(ble_unsel); save_ble_raw(rd,ble_round,time.monotonic_ns())
        rec={'event':'stageD_forward','dir':'BLE2UART','sent_len':len(p_fwd),'sent_sha256':sha256(p_fwd),'target_len':len(u_bytes),'target_sha256':sha256(u_bytes),'target_compare':an,'tail_len':len(tail),'ble_unselected_len':len(ble_unsel),'before_core':rt_core(bd),'after_core':rt_core(ad),'tx_sequence_delta':tx_delta,'rx_sequence_delta':rx_delta,'expected_encoding':'plain','expected_preview':exp_prev,'uart_segment_count':len(segs),'ok':ok}
        jwrite(rd/'record.json',rec); EV.add(**rec); d_results.append(rec)
        print('STAGE_D forward64 ok',ok,'uart',len(u_bytes),'fd',an['first_diff'],'txdelta',tx_delta,'preview_ok',ad.get('last_tx_preview')==exp_prev,flush=True)
        # D2/D3 uart.send text & hex
        if ok:
            cases=[('text',{'data':'A\\B','encoding':'text'},b'A\\B','text',preview_text(b'A\\B')),('hex',{'data':'41 00 FF 0D 0A','encoding':'hex'},b'A\x00\xff\r\n','hex',preview_text(b'A\x00\xff\r\n'))]
            for name,args,p_exp,enc,prev in cases:
                rd=RAW/'stageD'/f'send_{name}'; rd.mkdir(parents=True,exist_ok=True)
                ble_start=len(c.raw_notifs); u_start=cap.total_len(); c.clear_data()
                before=await ble_runtime_query(c,f'D_send_{name}_before'); bd=before.get('data') or {}
                resp=await c.v1('uart.send',args,timeout=10); after_resp=time.monotonic_ns()
                wait_dl=time.monotonic_ns()+5_000_000_000; u_bytes=b''
                while time.monotonic_ns()<wait_dl:
                    u_bytes,u_total=cap.slice_from(u_start)
                    if len(u_bytes)>=len(p_exp): break
                    await asyncio.sleep(0.001)
                await asyncio.sleep(0.2); u_bytes,u_end=cap.slice_from(u_start); segs=save_uart_segs(rd,cap,u_start,u_end)
                an=analyze_pair(p_exp,u_bytes); tail=u_bytes[len(p_exp):] if len(u_bytes)>len(p_exp) else b''
                ble_buf=c.take_data(); ble_round=list(c.raw_notifs[ble_start:]); ble_unsel=b''.join(x['data'] for x in ble_round)
                after=await ble_runtime_query(c,f'D_send_{name}_after'); ad=after.get('data') or {}
                await asyncio.sleep(0.15); stable=await ble_runtime_query(c,f'D_send_{name}_stable'); sd=stable.get('data') or {}
                resp_ok=bool(resp.get('ok') and (resp.get('data') or {}).get('sent')==len(p_exp))
                tx_delta=(ad.get('tx_sequence',0)-bd.get('tx_sequence',0)) if isinstance(ad.get('tx_sequence'),int) and isinstance(bd.get('tx_sequence'),int) else None
                rx_delta=(ad.get('rx_sequence',0)-bd.get('rx_sequence',0)) if isinstance(ad.get('rx_sequence'),int) and isinstance(bd.get('rx_sequence'),int) else None
                ok=bool(resp_ok and an['length_equal'] and an['first_diff'] is None and len(tail)==0 and len(ble_unsel)==0 and tx_delta==1 and rx_delta==0 and ad.get('last_bytes_sent')==len(p_exp) and ad.get('last_tx_encoding')==enc and ad.get('last_tx_preview')==prev and ad.get('last_send_at_ms',0)>=bd.get('last_send_at_ms',0) and rt_core(sd)==rt_core(ad))
                (rd/'request.json').write_text(json.dumps({'args':args},ensure_ascii=False,indent=1),encoding='utf-8')
                jwrite(rd/'response.json',mask(resp)); (rd/'expected.bin').write_bytes(p_exp); (rd/'uart_got.bin').write_bytes(u_bytes); (rd/'uart_tail.bin').write_bytes(tail); (rd/'ble_unselected.bin').write_bytes(ble_unsel); save_ble_raw(rd,ble_round,time.monotonic_ns())
                rec={'event':'stageD_uart_send','case':name,'args':args,'response_masked':mask(resp),'resp_ok':resp_ok,'sent_expected':len(p_exp),'response_sent':(resp.get('data') or {}).get('sent') if isinstance(resp.get('data'),dict) else None,'target_len':len(u_bytes),'target_sha256':sha256(u_bytes),'target_compare':an,'tail_len':len(tail),'ble_unselected_len':len(ble_unsel),'before_core':rt_core(bd),'after_core':rt_core(ad),'stable_core':rt_core(sd),'tx_sequence_delta':tx_delta,'rx_sequence_delta':rx_delta,'expected_encoding':enc,'expected_preview':prev,'actual_preview':ad.get('last_tx_preview'),'actual_encoding':ad.get('last_tx_encoding'),'actual_last_bytes_sent':ad.get('last_bytes_sent'),'uart_segment_count':len(segs),'ok':ok}
                jwrite(rd/'record.json',rec); EV.add(**rec); d_results.append(rec)
                print('STAGE_D send',name,'ok',ok,'uart',len(u_bytes),'fd',an['first_diff'],'sent',rec['response_sent'],'txdelta',tx_delta,'prev_ok',ad.get('last_tx_preview')==prev,flush=True)
                if not ok: break
        d_ok=bool(len(d_results)==3 and all(x['ok'] for x in d_results))
        EV.add(event='stageD_summary',ok=d_ok,cases=[{'case':x.get('case','forward64'),'ok':x['ok'],'tx_delta':x.get('tx_sequence_delta')} for x in d_results])
        if not d_ok: raise RuntimeError('Stage D failed')
        # ---------------- Stage E ----------------
        current_stage='E'; await c.login()
        F0=make_payload(64,'R01|E|F0|',seed='r01-e-f0'); F1=make_payload(48,'R01|E|F1|',seed='r01-e-f1'); F2=make_payload(32,'R01|E|F2|',seed='r01-e-f2'); F3=make_payload(80,'R01|E|F3|',seed='r01-e-f3')
        ops=[
          {'kind':'forward','payload':F0,'name':'F0'},
          {'kind':'send','args':{'data':'E-txt1','encoding':'text'},'payload':b'E-txt1','name':'T1'},
          {'kind':'forward','payload':F1,'name':'F1'},
          {'kind':'send','args':{'data':'41 42 43','encoding':'hex'},'payload':b'ABC','name':'H1'},
          {'kind':'forward','payload':F2,'name':'F2'},
          {'kind':'send','args':{'data':'E3','encoding':'text'},'payload':b'E3','name':'T2'},
          {'kind':'forward','payload':F3,'name':'F3'},
          {'kind':'send','args':{'data':'00 FF 0D 0A 5C','encoding':'hex'},'payload':b'\x00\xff\r\n\\','name':'H2'},
        ]
        for op in ops:
            op['payload']=op.get('payload')
            if 'payload' not in op or op.get('payload') is None: op['payload']=b''
            op['encoding']='plain' if op['kind']=='forward' else op['args']['encoding']
            op['preview']=preview_text(op['payload'])
        allowed_tuples={(0,'','')}
        for op in ops: allowed_tuples.add((len(op['payload']),op['encoding'],op['preview']))
        rd=RAW/'stageE'; rd.mkdir(parents=True,exist_ok=True)
        c.clear_data(); start_rt_resp=await ble_runtime_query(c,'E_start'); start_rt=get_rt(start_rt_resp); start_rx=start_rt.get('rx_sequence'); start_tx=start_rt.get('tx_sequence'); u_start=cap.total_len()
        if rt_tuple(start_rt) is not None: allowed_tuples.add(rt_tuple(start_rt))
        snaps=[]; tb_stop=asyncio.Event()
        async def tb_loop():
            i=0
            while not tb_stop.is_set():
                i+=1
                try:
                    r=await tb_runtime_query(f'E_tb_{i}'); d=r.get('data') or {}
                    rec={'source':'tb','index':i,'request_start_ns':r['request_start_ns'],'response_end_ns':r['response_end_ns'],'resp_ok':r['resp_ok'],'core':rt_core(d),'tuple':list(rt_tuple(d)) if rt_tuple(d) else None,'response_masked':r.get('response_masked')}
                    EV.add(event='stageE_snapshot',**rec); snaps.append(rec)
                except Exception as e:
                    rec={'source':'tb','index':i,'resp_ok':False,'error':f'{type(e).__name__}: {e}'}; EV.add(event='stageE_snapshot',**rec); snaps.append(rec)
                await asyncio.sleep(0.05)
        tb_task=asyncio.create_task(tb_loop())
        op_recs=[]; e_ok=True; total_out=bytearray()
        for oi,op in enumerate(ops):
            u_off=cap.total_len()
            # BLE snapshot immediately before op (sequential between ops)
            br=await ble_runtime_query(c,f'E_op{oi}_before'); bd=br.get('data') or {}
            rsnap={'source':'ble','index':oi,'request_start_ns':br['request_start_ns'],'response_end_ns':br['response_end_ns'],'resp_ok':br['resp_ok'],'core':rt_core(bd),'tuple':list(rt_tuple(bd)) if rt_tuple(bd) else None,'response_masked':br.get('response_masked'),'phase':f'before_op{oi}'}
            EV.add(event='stageE_snapshot',**rsnap); snaps.append(rsnap)
            if op['kind']=='forward':
                await c.cli.write_gatt_char(DATA_RX,op['payload'],response=True)
                op_result={'kind':'forward','sent_len':len(op['payload']),'resp_ok':True}
            else:
                resp=await c.v1('uart.send',op['args'],timeout=10); op_result={'kind':'send','args':op['args'],'response_masked':mask(resp),'resp_ok':bool(resp.get('ok') and (resp.get('data') or {}).get('sent')==len(op['payload'])),'response_sent':(resp.get('data') or {}).get('sent') if isinstance(resp.get('data'),dict) else None}
            wait_dl=time.monotonic_ns()+5_000_000_000; seg_bytes=b''
            while time.monotonic_ns()<wait_dl:
                seg_bytes,seg_total=cap.slice_from(u_off)
                if len(seg_bytes)>=len(op['payload']): break
                await asyncio.sleep(0.001)
            await asyncio.sleep(0.12); seg_bytes,seg_end=cap.slice_from(u_off); tail=seg_bytes[len(op['payload']):] if len(seg_bytes)>len(op['payload']) else b''
            an=analyze_pair(op['payload'],seg_bytes)
            after=await ble_runtime_query(c,f'E_op{oi}_after'); ad=after.get('data') or {}
            asnap={'source':'ble','index':oi,'request_start_ns':after['request_start_ns'],'response_end_ns':after['response_end_ns'],'resp_ok':after['resp_ok'],'core':rt_core(ad),'tuple':list(rt_tuple(ad)) if rt_tuple(ad) else None,'response_masked':after.get('response_masked'),'phase':f'after_op{oi}'}
            EV.add(event='stageE_snapshot',**asnap); snaps.append(asnap)
            exp_tx=(bd.get('tx_sequence')+1) if isinstance(bd.get('tx_sequence'),int) else None
            step_ok=bool(op_result.get('resp_ok') and an['length_equal'] and an['first_diff'] is None and len(tail)==0 and ad.get('tx_sequence')==exp_tx and ad.get('rx_sequence')==start_rx and rt_tuple(ad)==(len(op['payload']),op['encoding'],op['preview']))
            rec={'event':'stageE_op','index':oi,'name':op['name'],'kind':op['kind'],'encoding':op['encoding'],'payload_len':len(op['payload']),'payload_sha256':sha256(op['payload']),'expected_preview':op['preview'],'before_core':rt_core(bd),'after_core':rt_core(ad),'result':op_result,'target_len':len(seg_bytes),'target_sha256':sha256(seg_bytes),'target_compare':an,'tail_len':len(tail),'step_tx_expected':exp_tx,'step_ok':step_ok}
            jwrite(rd/f'op{oi}_{op["name"]}.json',rec); EV.add(**rec); op_recs.append(rec)
            total_out.extend(seg_bytes)
            print('STAGE_E op',oi,op['name'],'ok',step_ok,'tx_before',bd.get('tx_sequence'),'tx_after',ad.get('tx_sequence'),'tuple_ok',rt_tuple(ad)==(len(op['payload']),op['encoding'],op['preview']),flush=True)
            if not step_ok: e_ok=False; break
        await asyncio.sleep(0.2); tb_stop.set(); await tb_task
        final_ble=await ble_runtime_query(c,'E_final_ble'); final_tb=await tb_runtime_query('E_final_tb'); await asyncio.sleep(0.2); final_ble2=await ble_runtime_query(c,'E_final_ble2')
        bd=final_ble.get('data') or {}; td=final_tb.get('data') or {}; bd2=final_ble2.get('data') or {}
        cmp=compare_runtime(bd,td)
        out_bytes,out_end=cap.slice_from(u_start); expected_all=b''.join(op['payload'] for op in ops)
        out_an=analyze_pair(expected_all,out_bytes); out_tail=out_bytes[len(expected_all):] if len(out_bytes)>len(expected_all) else b''
        ble_unsel=c.take_data(); ble_raw=c.raw_notifs[:]
        # validate snapshots
        snap_bad=[s for s in snaps if not s.get('resp_ok') or s.get('tuple') not in [list(t) for t in allowed_tuples] or not isinstance(s.get('core',{}).get('rx_sequence'),int) or s['core'].get('rx_sequence')!=start_rx or not isinstance(s['core'].get('tx_sequence'),int) or s['core'].get('tx_sequence',-1)<start_tx or s['core'].get('tx_sequence',999999)>start_tx+len(ops)]
        tb_snaps=[s for s in snaps if s['source']=='tb' and s.get('resp_ok')]
        tb_concurrent=[s for s in tb_snaps if isinstance(s.get('core',{}).get('tx_sequence'),int) and start_tx < s['core']['tx_sequence'] <= start_tx+len(ops)]
        out_correct=bool(len(op_recs)==len(ops) and all(x['step_ok'] for x in op_recs) and len(out_bytes)==len(expected_all) and out_an['length_equal'] and out_an['first_diff'] is None and len(out_tail)==0 and len(ble_unsel)==0)
        final_ok=bool(final_ble.get('resp_ok') and final_tb.get('resp_ok') and final_ble2.get('resp_ok') and cmp.get('equal') and bd.get('tx_sequence')==start_tx+len(ops) and bd.get('rx_sequence')==start_rx and rt_tuple(bd)==(len(ops[-1]['payload']),ops[-1]['encoding'],ops[-1]['preview']) and rt_core(bd)==rt_core(bd2) and len(tb_concurrent)>=1 and len(snap_bad)==0)
        e_ok=bool(e_ok and out_correct and final_ok)
        save_uart_segs(rd,cap,u_start,out_end); save_ble_raw(rd,ble_raw,start_rt.get('t',0) if False else time.monotonic_ns())
        jwrite(rd/'snapshots.json',snaps); (rd/'expected_concat.bin').write_bytes(expected_all); (rd/'uart_output.bin').write_bytes(out_bytes)
        rec={'event':'stageE_summary','ok':e_ok,'ops':len(ops),'ops_ok':len([x for x in op_recs if x['step_ok']]),'start_tx_sequence':start_tx,'final_tx_sequence':bd.get('tx_sequence'),'expected_tx_sequence':start_tx+len(ops),'start_rx_sequence':start_rx,'final_rx_sequence':bd.get('rx_sequence'),'tf_out_len':len(out_bytes),'expected_out_len':len(expected_all),'out_compare':out_an,'out_tail_len':len(out_tail),'ble_unselected_len':len(ble_unsel),'snapshot_count':len(snaps),'tb_snapshot_count':len(tb_snaps),'tb_concurrent_progress_snapshots':len(tb_concurrent),'snap_bad_count':len(snap_bad),'snap_bad':snap_bad[:5],'final_ble_tb_compare':cmp,'final_core':rt_core(bd),'final_stable':rt_core(bd)==rt_core(bd2),'ok':e_ok}
        jwrite(rd/'record.json',rec); EV.add(**rec)
        print('STAGE_E summary ok',e_ok,'tx',start_tx,'->',bd.get('tx_sequence'),'out',len(out_bytes),'tb_snaps',len(tb_snaps),'tb_progress',len(tb_concurrent),'bad',len(snap_bad),flush=True)
        if not e_ok: raise RuntimeError('Stage E failed')
        # ---------------- Stage F ----------------
        current_stage='F'; await c.login(); await configure_route(c,(0,0,1),'R01_F_MQTT_EXCLUSIVE')
        rd=RAW/'stageF'; rd.mkdir(parents=True,exist_ok=True)
        u_start=cap.total_len(); c.clear_data()
        before_b=await ble_runtime_query(c,'F_before_ble'); before_t=await tb_runtime_query('F_before_tb')
        resp=await c.v1('uart.send',{'data':'F-REJECT','encoding':'text'},timeout=10)
        await asyncio.sleep(0.5)
        u_out,u_end=cap.slice_from(u_start); segs=save_uart_segs(rd,cap,u_start,u_end)
        ble_buf=c.take_data(); ble_round=c.raw_notifs[:]
        after_b=await ble_runtime_query(c,'F_after_ble'); after_t=await tb_runtime_query('F_after_tb')
        err=resp.get('error') if isinstance(resp,dict) else None; err_code=(err.get('code') if isinstance(err,dict) else None) or (resp.get('error_code') if isinstance(resp,dict) else None)
        before_d=before_b.get('data') or {}; after_d=after_b.get('data') or {}
        resp_rejected=bool(resp.get('ok') is False and (err_code=='guard_rejected' or (isinstance(err,str) and err=='guard_rejected')))
        stats_same=bool(rt_core(before_d)==rt_core(after_d) and rt_core(before_d)==rt_core(before_t.get('data')) and rt_core(before_t.get('data'))==rt_core(after_t.get('data')))
        cfgnow=await c.v1('config.get',{'domains':['datapipe']},timeout=15); dpnow=(cfgnow.get('data') or {}).get('datapipe') or {}
        route_excl=bool((dpnow.get('saved') or {})=={'data_route_uart1':0,'data_route_ble':0,'data_route_mqtt':1} and (dpnow.get('effective') or {})==(dpnow.get('saved') or {}) and dpnow.get('mqtt_exclusive') is True and dpnow.get('loopback') is False)
        f_ok=bool(resp_rejected and len(u_out)==0 and len(ble_buf)==0 and stats_same and route_excl and before_b.get('resp_ok') and after_b.get('resp_ok') and before_t.get('resp_ok') and after_t.get('resp_ok'))
        jwrite(rd/'response.json',mask(resp)); (rd/'uart_output.bin').write_bytes(u_out)
        rec={'event':'stageF_mqtt_exclusive','response_masked':mask(resp),'error_code':err_code,'resp_rejected':resp_rejected,'route':dpnow,'route_exclusive_ok':route_excl,'uart_output_len':len(u_out),'ble_unselected_len':len(ble_buf),'before_core':rt_core(before_d),'after_core':rt_core(after_d),'before_tb_core':rt_core(before_t.get('data')),'after_tb_core':rt_core(after_t.get('data')),'stats_same':stats_same,'uart_segment_count':len(segs),'ok':f_ok}
        jwrite(rd/'record.json',rec); EV.add(**rec)
        print('STAGE_F ok',f_ok,'resp_rejected',resp_rejected,'err',err_code,'uart_out',len(u_out),'stats_same',stats_same,'excl',route_excl,flush=True)
        if not f_ok: raise RuntimeError('Stage F failed')
        # ---------------- Stage G ----------------
        current_stage='G'; await c.login(); await configure_route(c,(2,5,2),'R01_G_restore2_5_2')
        cfgG=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20); dcG=cfgG.get('data') or {}
        uaG=dcG.get('uart') or {}; dpG=dcG.get('datapipe') or {}; mqG=dcG.get('mqtt') or {}; netG=dcG.get('network') or {}; rtG=await get_uart_runtime(c)
        frameG,reasonG=uart_matches_saved_active(uaG,rtG.get('active'),115200,8,'none',1,'8N1')
        uuid=env('IOTHUB_TB_DEVICE_UUID',required=True); stgG,attrsG=tb_request('GET',f'/api/plugins/telemetry/DEVICE/{uuid}/values/attributes/SHARED_SCOPE')
        cfgG_ok=bool(uaG==bua and (dpG.get('saved') or {})==ROUTE_BASE and (dpG.get('effective') or {})==ROUTE_BASE and dpG.get('loopback') is False and dpG.get('mqtt_exclusive') is False and all(mqG.get(k)==bmq.get(k) for k in MQ_KEYS) and all(netG.get(k)==bnet.get(k) for k in NET_KEYS) and frameG and rtG.get('runtime_available') and rtG.get('driver_installed') and stgG==200 and attrsG==[])
        EV.add(event='stageG_restore',uart=uaG,routes=dpG,mqtt=mask_net(mqG),network_match=all(netG.get(k)==bnet.get(k) for k in NET_KEYS),shared_attrs=attrsG,uart_runtime={k:rtG.get(k) for k in RUNTIME_KEYS},ok=cfgG_ok)
        if not cfgG_ok: raise RuntimeError('Stage G restore config mismatch')
        rd=RAW/'stageG'; rd.mkdir(parents=True,exist_ok=True)
        st_start=await c.v1('device.status',{},timeout=15); dstart=st_start.get('data') or {}; upstart=dstart.get('uptime_ms'); reset_start=dstart.get('reset_reason')
        serial_mark=serial_size(); obs_t0=time.monotonic_ns(); fail_ev=asyncio.Event(); tel=[]; blechk=[]; obs_fail=None
        try:
            base_tel=await asyncio.to_thread(tb_telemetry_once)
        except Exception as e:
            base_tel={'error':f'{type(e).__name__}: {e}','age_s':None,'latest_ts_ms':None}
        last_ts={'v':base_tel.get('latest_ts_ms')}; prev_up={'v':upstart}
        async def sleep_until_ns(target):
            while True:
                now=time.monotonic_ns()
                if now>=target or fail_ev.is_set(): return
                await asyncio.sleep(min(0.4,max(0.01,(target-now)/1e9)))
        async def tel_loop():
            nonlocal obs_fail
            for i in range(12):
                await sleep_until_ns(obs_t0+10_000_000_000*(i+1))
                if fail_ev.is_set(): return
                try: t=await asyncio.to_thread(tb_telemetry_once)
                except Exception as e:
                    rec={'event':'stageG_telemetry','index':i+1,'scheduled_s':10*(i+1),'ok':False,'error':f'{type(e).__name__}: {e}'}; EV.add(**rec); tel.append(rec); obs_fail=rec; fail_ev.set(); return
                advanced=bool(last_ts['v'] is not None and t['latest_ts_ms']>last_ts['v']); prev=last_ts['v']; last_ts['v']=t['latest_ts_ms']
                rec={'event':'stageG_telemetry','index':i+1,'scheduled_s':10*(i+1),'host_rel_s':round((time.monotonic_ns()-obs_t0)/1e9,3),**t,'previous_latest_ts_ms':prev,'advanced':advanced,'ok':bool(t['http_status']==200 and advanced and t['age_s']<60)}
                EV.add(**rec); tel.append(rec)
                if not rec['ok']: obs_fail=rec; fail_ev.set(); return
        async def ble_loop():
            nonlocal obs_fail
            for i in range(6):
                await sleep_until_ns(obs_t0+20_000_000_000*(i+1))
                if fail_ev.is_set(): return
                try:
                    await c.login(); sr=await c.v1('device.status',{},timeout=12)
                except Exception as e:
                    rec={'event':'stageG_ble','index':i+1,'scheduled_s':20*(i+1),'ok':False,'error':f'{type(e).__name__}: {e}'}; EV.add(**rec); blechk.append(rec); obs_fail=rec; fail_ev.set(); return
                d=sr.get('data') or {}; up=d.get('uptime_ms'); rsn=d.get('reset_reason'); mq=d.get('mqtt') or {}; net=d.get('network') or {}
                ok=bool(sr.get('ok') and up is not None and prev_up['v'] is not None and up>prev_up['v'] and rsn==reset_start and c.cli.is_connected and mq.get('connected') is True and net.get('sta_connected') is True and net.get('sta_has_ip') is True)
                rec={'event':'stageG_ble','index':i+1,'scheduled_s':20*(i+1),'host_rel_s':round((time.monotonic_ns()-obs_t0)/1e9,3),'uptime_ms':up,'uptime_prev_ms':prev_up['v'],'reset_reason':rsn,'reset_reason_start':reset_start,'mqtt_connected':mq.get('connected'),'network_selected':{k:net.get(k) for k in ('sta_connected','sta_has_ip','cfg_state','mqtt_connected')},'ok':ok}
                EV.add(**rec); blechk.append(rec)
                if up is not None: prev_up['v']=up
                if not ok: obs_fail=rec; fail_ev.set(); return
        t1=asyncio.create_task(tel_loop()); t2=asyncio.create_task(ble_loop()); await asyncio.gather(t1,t2)
        obs_end=time.monotonic_ns(); obs_duration=round((obs_end-obs_t0)/1e9,3)
        seg=serial_since(serial_mark)
        boots=[redact_macs(l) for l in seg.splitlines() if BOOT_RE.search(l)]
        ble_disc=[redact_macs(l) for l in seg.splitlines() if 'central disconnected' in l]
        mq_disc=[redact_macs(l) for l in seg.splitlines() if re.search(r'MQTT_EVENT_DISCONNECTED|mqtt.*disconnected|MQTT.*disconnect',l,re.I)]
        net_disc=[redact_macs(l) for l in seg.splitlines() if re.search(r'sta.*disconnect|wifi.*disconnect|lost ip|disconnected reason',l,re.I) and 'central disconnected' not in l]
        obs_ok=bool(obs_fail is None and len(tel)==12 and len(blechk)==6 and all(x['ok'] for x in tel) and all(x['ok'] for x in blechk) and obs_duration>=119.0 and len(boots)==0 and len(ble_disc)==0 and len(mq_disc)==0 and len(net_disc)==0)
        await c.login(); infoF=await c.v1('device.info',{},timeout=10); stF=await c.v1('device.status',{},timeout=15)
        cfgF=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20); dcF=cfgF.get('data') or {}; uaF=dcF.get('uart') or {}; dpF=dcF.get('datapipe') or {}; mqF=dcF.get('mqtt') or {}; netF=dcF.get('network') or {}; rtF=await get_uart_runtime(c)
        frameF,reasonF=uart_matches_saved_active(uaF,rtF.get('active'),115200,8,'none',1,'8N1'); stgF,attrsF=tb_request('GET',f'/api/plugins/telemetry/DEVICE/{uuid}/values/attributes/SHARED_SCOPE')
        try: telF=await asyncio.to_thread(tb_telemetry_once)
        except Exception as e: telF={'error':f'{type(e).__name__}: {e}','age_s':None}
        dF=stF.get('data') or {}
        idF_ok=bool(infoF.get('ok') and (infoF.get('data') or {}).get('device_id')==EXPECT_DEV and (infoF.get('data') or {}).get('build_sha')==EXPECT_SHA and (infoF.get('data') or {}).get('firmware')==EXPECT_VER)
        final_cfg_ok=bool(uaF==bua and (dpF.get('saved') or {})==ROUTE_BASE and (dpF.get('effective') or {})==ROUTE_BASE and dpF.get('loopback') is False and all(mqF.get(k)==bmq.get(k) for k in MQ_KEYS) and all(netF.get(k)==bnet.get(k) for k in NET_KEYS) and frameF and rtF.get('runtime_available') and rtF.get('driver_installed') and (dF.get('mqtt') or {}).get('connected') is True and stgF==200 and attrsF==[])
        no_reboot_final=bool(dF.get('uptime_ms') is not None and upstart is not None and dF.get('uptime_ms')>upstart and dF.get('reset_reason')==reset_start)
        # runtime stats must remain stable at final readback (last op H2 tuple; tx_sequence ended at start+8)
        runtime_stable=bool(isinstance(rtF.get('rx_sequence'),int) and rtF.get('rx_sequence')==start_rx and isinstance(rtF.get('tx_sequence'),int) and rtF.get('tx_sequence')==start_tx+len(ops) and rt_tuple(rtF)==(len(ops[-1]['payload']),ops[-1]['encoding'],ops[-1]['preview']))
        final_ok=bool(idF_ok and final_cfg_ok and no_reboot_final and runtime_stable and telF.get('age_s') is not None and telF.get('age_s',999)<120)
        g_ok=bool(obs_ok and final_ok)
        jwrite(rd/'telemetry.json',tel); jwrite(rd/'ble_checks.json',blechk); jwrite(rd/'final_readback.json',{'device_info':mask(infoF),'id_ok':idF_ok,'status_mqtt':(dF.get('mqtt') or {}),'uptime_start':upstart,'uptime_final':dF.get('uptime_ms'),'reset_reason_start':reset_start,'reset_reason_final':dF.get('reset_reason'),'no_reboot':no_reboot_final,'uart':uaF,'uart_runtime':{k:rtF.get(k) for k in RUNTIME_KEYS},'uart_frame_ok':frameF,'routes':dpF,'routes_ok':(dpF.get('saved') or {})==ROUTE_BASE and (dpF.get('effective') or {})==ROUTE_BASE and dpF.get('loopback') is False,'mqtt':mask_net(mqF),'mqtt_match':all(mqF.get(k)==bmq.get(k) for k in MQ_KEYS),'network_match':all(netF.get(k)==bnet.get(k) for k in NET_KEYS),'shared_attrs':attrsF,'shared_attrs_empty':attrsF==[],'telemetry_final':telF,'runtime_stable':runtime_stable,'final_cfg_ok':final_cfg_ok,'final_ok':final_ok})
        EV.add(event='stageG_summary',ok=g_ok,observation_ok=obs_ok,final_ok=final_ok,duration_s=obs_duration,telemetry_checks=len(tel),telemetry_ok=sum(1 for x in tel if x['ok']),ble_checks=len(blechk),ble_ok=sum(1 for x in blechk if x['ok']),serial_boot_markers=len(boots),serial_ble_disconnects=len(ble_disc),serial_mqtt_disconnects=len(mq_disc),serial_network_disconnects=len(net_disc),final_readback={'id_ok':idF_ok,'cfg_ok':final_cfg_ok,'no_reboot':no_reboot_final,'runtime_stable':runtime_stable,'telemetry_age_s':telF.get('age_s')})
        print('STAGE_G ok',g_ok,'obs',obs_ok,'dur',obs_duration,'tel',len([x for x in tel if x['ok']]),'ble',len([x for x in blechk if x['ok']]),'final',final_ok,'runtime_stable',runtime_stable,flush=True)
        if not g_ok: raise RuntimeError('Stage G failed')
        overall=True
        EVCTL.add(event='summary',phase='R01_DEVICE_A_G',overall_ok=overall,stages={'B':b_ok,'C':c_ok,'D':d_ok,'E':e_ok,'F':f_ok,'G':g_ok},candidate=EXPECT_VER,build_sha=EXPECT_SHA,device=EXPECT_DEV)
        print('SUMMARY',json.dumps({'overall_ok':overall,'B':b_ok,'C':c_ok,'D':d_ok,'E':e_ok,'F':f_ok,'G':g_ok},ensure_ascii=False),flush=True)
        return overall
    except Exception as e:
        failed={'event':'exception','stage':current_stage,'error':f'{type(e).__name__}: {e}','traceback':traceback.format_exc()}; EVCTL.add(**failed); print('EXCEPTION',current_stage,failed['error'],flush=True); traceback.print_exc(); return False
    finally:
        if cap is not None:
            try: cap.stop()
            except Exception: pass
        if uart is not None:
            try: uart.close()
            except Exception: pass
        await restore_route('script_end')
        if c is not None:
            try: await c.close()
            except Exception: pass
ok=asyncio.run(main()); sys.exit(0 if ok else 2)
