import asyncio, sys, json, time, hashlib, base64, re, os, threading, traceback, urllib.request
from pathlib import Path
from bleak import BleakClient
sys.path.insert(0, '/tmp/dp07c-r11-20261220')
from dp07a_lib import *

EV=Evidence('/tmp/dp07c-r11-20261220/evidence/stageE_rounds_r11.jsonl', reset=True)
EVCTL=Evidence('/tmp/dp07c-r11-20261220/evidence/stageE_control_r11.jsonl', reset=True)
RAW=Path('/tmp/dp07c-r11-20261220/evidence/stageE_raw'); RAW.mkdir(parents=True,exist_ok=True)
BASE=json.loads(Path('/tmp/dp07c-r11-20261220/state/baseline.json').read_text())
ROUTE_WANT={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}
NET_KEYS=['net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2']
BOOT_RE=re.compile(r'rst:0x|ESP-ROM:esp32|app_init: App version:|boot: Loaded app from partition')

def redact_macs(s):
    s=re.sub(r'(?i)(?<![0-9a-f])([0-9a-f]{2}:){5}[0-9a-f]{2}(?![0-9a-f])','<mac>',s)
    s=re.sub(r'(?i)iothub-[0-9a-f]{12}','iothub-<mac>',s)
    return s
def serial_txt_since(mark): return serial_since(mark)
class DiagBleClient(BleClient):
    def __init__(self, cli, address):
        super().__init__(cli, address); self.raw_notifs=[]; self.conn_gen=0
    def _on_data(self, _c, data):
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
def measured_uart_write(uart,data):
    t0=time.monotonic_ns(); ret=uart.ser.write(data); t1=time.monotonic_ns(); uart.ser.flush(); t2=time.monotonic_ns()
    return {'type':'uart','t_before_ns':t0,'t_after_write_ns':t1,'t_after_flush_ns':t2,'input_len':len(data),'return_len':ret,'actual_write_len':ret}
async def measured_ble_write(c,data,chunk=64):
    t0=time.monotonic_ns(); written=0; chunks=[]
    for i in range(0,len(data),chunk):
        d=data[i:i+chunk]; await c.cli.write_gatt_char(DATA_RX,d,response=True); written+=len(d); chunks.append(len(d))
    t1=time.monotonic_ns()
    return {'type':'ble','t_before_ns':t0,'t_after_write_ns':t1,'elapsed_ns':t1-t0,'input_len':len(data),'return_len':written,'actual_write_len':written,'chunk':chunk,'chunk_count':len(chunks)}

async def tb_twoway(payload,timeout=25):
    uuid=env('IOTHUB_TB_DEVICE_UUID',required=True); t0=time.monotonic()
    st,b=await asyncio.to_thread(http_json,'POST',tb_base()+f'/api/rpc/twoway/{uuid}',body=payload,headers={**tb_headers(),'Content-Type':'application/json'},timeout=timeout)
    return st,b,round((time.monotonic()-t0)*1000,1)
def set_shared_data(p):
    val=base64.b64encode(p).decode()
    return tb_request('POST',f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/attributes/SHARED_SCOPE",body={'data':val})
def delete_shared_data():
    return tb_request('DELETE',f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/SHARED_SCOPE?keys=data")
def get_shared_attrs():
    return tb_request('GET',f"/api/plugins/telemetry/DEVICE/{env('IOTHUB_TB_DEVICE_UUID')}/values/attributes/SHARED_SCOPE")
def scan_serial_segment(seg,want_id):
    lines=seg.splitlines(); rpc=[]; boots=[]
    want=str(want_id)
    id_pat=re.compile(r'"id"\s*:\s*"'+re.escape(want)+r'"')
    for i,l in enumerate(lines):
        if BOOT_RE.search(l): boots.append({'idx':i,'line':redact_macs(l)})
        m=re.search(r'rpc resp -> (\S+): (\{.*)$',l)
        if m and id_pat.search(m.group(2)):
            rpc.append({'idx':i,'topic':m.group(1),'suffix':m.group(1).rsplit('/',1)[-1],'line_preview':redact_macs(l)[:400],'matched_id':want})
    return rpc,boots
async def wait_serial_rpc(mark,want_id,timeout=15.0):
    t0=time.monotonic_ns(); dl=t0+int(timeout*1e9)
    while time.monotonic_ns()<dl:
        seg=serial_since(mark); rpc,boots=scan_serial_segment(seg,want_id)
        if rpc: return rpc[-1],seg
        await asyncio.sleep(0.02)
    seg=serial_since(mark); rpc,boots=scan_serial_segment(seg,want_id)
    return (rpc[-1] if rpc else None),seg
async def tb_call_logged(event_name,payload,ev,evctl,timeout=25.0):
    mark=serial_size(); st,b,ms=await tb_twoway(payload,timeout=timeout)
    want=payload.get('params',{}).get('id')
    sresp,seg=await wait_serial_rpc(mark,want,15.0) if want else (None,'')
    rec={'event':event_name,'request':mask(payload),'http_status':st,'elapsed_ms':ms,'response':mask_net(b) if isinstance(b,dict) else str(b)[:300],'serial_response':sresp,'serial_response_found':bool(sresp)}
    ev.add(**rec)
    return st,b,ms,rec,mark,seg,sresp
async def wait_mqtt_ready(c,timeout=35.0):
    t0=time.monotonic(); last=None
    while time.monotonic()-t0<timeout:
        st=await c.v1('device.status',{},timeout=10); last=st
        d=st.get('data') or {}
        if (d.get('mqtt') or {}).get('connected') is True and (d.get('network') or {}).get('sta_has_ip') is True:
            return st
        await asyncio.sleep(0.5)
    raise TimeoutError(f'MQTT not ready after reboot: {mask(last)}')
async def open_diag(label,counter):
    counter['n']+=1; conn_gen=counter['n']
    addr=env('IOTHUB_BLE_ADDR',required=True); cli=BleakClient(addr,timeout=15); await cli.connect()
    x=DiagBleClient(cli,addr); x.conn_gen=conn_gen
    await cli.start_notify(CMD_TX,x._on_cmd); await cli.start_notify(DATA_TX,x._on_data); await asyncio.sleep(0.15); await x.login()
    EVCTL.add(event='ble_session_open',label=label,conn_gen=conn_gen,subscription_generation=x.subscription_generation)
    return x
async def reconnect_after_reboot(old_c,label,counter,max_wait=45.0):
    t0=time.monotonic()
    while time.monotonic()-t0<8.0 and old_c is not None and old_c.cli.is_connected:
        await asyncio.sleep(0.1)
    old_connected_still=bool(old_c is not None and old_c.cli.is_connected)
    try:
        if old_c is not None: await old_c.close()
    except Exception: pass
    if old_connected_still:
        raise RuntimeError('old BLE connection did not drop within 8s after config.set')
    deadline=time.monotonic()+max_wait; attempts=0; last=None
    while time.monotonic()<deadline:
        attempts+=1
        counter['n']+=1; conn_gen=counter['n']
        try:
            addr=env('IOTHUB_BLE_ADDR',required=True); cli=BleakClient(addr,timeout=5); await cli.connect()
            x=DiagBleClient(cli,addr); x.conn_gen=conn_gen
            await cli.start_notify(CMD_TX,x._on_cmd); await cli.start_notify(DATA_TX,x._on_data); await asyncio.sleep(0.15); await x.login()
            EVCTL.add(event='ble_session_open',label=label,conn_gen=conn_gen,subscription_generation=x.subscription_generation,reconnect_attempts=attempts)
            return x,attempts,None
        except Exception as e:
            last=f'{type(e).__name__}: {e}'; await asyncio.sleep(0.4)
    raise RuntimeError(f'BLE reconnect failed after reboot ({attempts} attempts): {last}')
def save_serial_segment(rdname,seg,want_id=None):
    lines=[redact_macs(l) for l in seg.splitlines()]
    p=RAW/rdname; p.write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
    rpc,boots=scan_serial_segment(seg,want_id) if want_id else ([],[])
    return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'line_count':len(lines),'boot_markers':boots,'boot_first_idx':(boots[0]['idx'] if boots else None),'serial_rpc':rpc,'reply_before_reboot':bool(rpc and boots and rpc[0]['idx']<boots[0]['idx'])}
async def start_uart_capture(baud):
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(baud,8,'none',1)
    if int(uart.ser.baudrate)!=baud or uart.ser.bytesize!=8 or uart.ser.parity!='N' or uart.ser.stopbits!=1: raise RuntimeError(f'host UART configure mismatch {baud}')
    await asyncio.to_thread(uart.flush_input); cap=UartCapture(uart); cap.start(); await asyncio.sleep(0.15)
    pre,pre_total=cap.slice_from(0)
    return uart,cap,pre,pre_total
async def stop_uart_capture(cap,uart):
    if cap is not None:
        try: cap.stop()
        except Exception: pass
    if uart is not None:
        try: uart.close()
        except Exception: pass
async def byte_bidir(c,cap,uart,tag,phase_dir):
    out={}
    # UART -> BLE
    p=make_payload(128,f'R11|E|{tag}|U2B|',seed=f'r11e-{tag}-u2b')
    ble_start=len(c.raw_notifs); u_start=cap.total_len(); t0=time.monotonic_ns()
    wu=await asyncio.to_thread(measured_uart_write,uart,p)
    wait_dl=t0+4_000_000_000; ble_bytes=b''
    while time.monotonic_ns()<wait_dl:
        ble_bytes=b''.join(x['data'] for x in c.raw_notifs[ble_start:])
        if len(ble_bytes)>=len(p): break
        await asyncio.sleep(0.001)
    await asyncio.sleep(0.15); tail_wait_ns=time.monotonic_ns()
    ble_buf=c.take_data(); ble_end=len(c.raw_notifs)
    ble_bytes=b''.join(x['data'] for x in c.raw_notifs[ble_start:ble_end])
    ble_round=list(c.raw_notifs[ble_start:ble_end])
    u_unselected,u_tmp=cap.slice_from(u_start)
    u_unsegs=cap.slice_segs(u_start,u_tmp)
    an_u2b=analyze_pair(p,ble_bytes)
    rd=RAW/phase_dir/'u2b'; rd.mkdir(parents=True,exist_ok=True)
    (rd/'sent.bin').write_bytes(p); (rd/'ble_target.bin').write_bytes(ble_bytes); (rd/'ble_tail.bin').write_bytes(b'' if len(ble_bytes)<=len(p) else ble_bytes[len(p):]); (rd/'ble_buffer.bin').write_bytes(ble_buf)
    (rd/'ble_notifications.jsonl').write_text('\n'.join(json.dumps({'seq':x['seq'],'mono_ns':x['mono_ns'],'rel_ns':x['mono_ns']-t0,'len':x['len'],'sha256':hashlib.sha256(x['data']).hexdigest(),'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen'],'data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False) for x in ble_round)+('\n' if ble_round else ''),encoding='utf-8')
    (rd/'uart_unselected.bin').write_bytes(u_unselected)
    (rd/'uart_read_segments.jsonl').write_text('\n'.join(json.dumps({'mono_ns':s['mono_ns'],'len':s['len'],'sha256':hashlib.sha256(s['data']).hexdigest(),'data_b64':base64.b64encode(s['data']).decode()},ensure_ascii=False) for s in u_unsegs)+('\n' if u_unsegs else ''),encoding='utf-8')
    (rd/'serial_excerpt.log').write_text('',encoding='utf-8')
    ok_u2b=bool(wu.get('actual_write_len')==128 and an_u2b['length_equal'] and an_u2b['first_diff'] is None and len(u_unselected)==0 and ble_buf==ble_bytes and len(cap.errors_copy())==0)
    out['u2b']={'ok':ok_u2b,'sent_len':len(p),'sent_sha256':sha256(p),'write':wu,'got_len':len(ble_bytes),'got_sha256':sha256(ble_bytes),'compare':an_u2b,'tail_len':max(0,len(ble_bytes)-len(p)),'unselected_uart_len':len(u_unselected),'unselected_uart_sha256':sha256(u_unselected),'notify_count':len(ble_round),'notify_lens':[x['len'] for x in ble_round],'ble_buffer_equals_callback':bool(ble_buf==ble_bytes),'ble_buffer_sha256':sha256(ble_buf),'raw_dir':str(rd),'t_start_ns':t0,'wait_end_ns':tail_wait_ns}
    rec={'event':'byte_u2b','tag':tag,'phase_dir':phase_dir,**out['u2b']};(rd/'round_record.json').write_text(json.dumps(rec,ensure_ascii=False,indent=1),encoding='utf-8'); EV.add(**rec)
    # BLE -> UART
    p2=make_payload(128,f'R11|E|{tag}|B2U|',seed=f'r11e-{tag}-b2u')
    ble_start2=len(c.raw_notifs); u_start2=cap.total_len(); t1=time.monotonic_ns()
    wb=await measured_ble_write(c,p2,64)
    wait_dl=t1+4_000_000_000; u_bytes=b''
    while time.monotonic_ns()<wait_dl:
        u_bytes,_=cap.slice_from(u_start2)
        if len(u_bytes)>=len(p2): break
        await asyncio.sleep(0.001)
    await asyncio.sleep(0.15); t_end=time.monotonic_ns()
    u_all,u_end_total=cap.slice_from(u_start2); u_segs=cap.slice_segs(u_start2,u_end_total)
    u_tail=u_all[len(p2):] if len(u_all)>len(p2) else b''
    ble_buf2=c.take_data(); ble_end2=len(c.raw_notifs)
    ble_extra=list(c.raw_notifs[ble_start2:ble_end2]); ble_extra_bytes=b''.join(x['data'] for x in ble_extra)
    an_b2u=analyze_pair(p2,u_all)
    rd2=RAW/phase_dir/'b2u'; rd2.mkdir(parents=True,exist_ok=True)
    (rd2/'sent.bin').write_bytes(p2); (rd2/'uart_target.bin').write_bytes(u_all); (rd2/'uart_tail.bin').write_bytes(u_tail); (rd2/'ble_extra.bin').write_bytes(ble_extra_bytes)
    (rd2/'uart_read_segments.jsonl').write_text('\n'.join(json.dumps({'mono_ns':s['mono_ns'],'rel_ns':s['mono_ns']-t1,'global_off':s['off'],'slice_off':s['slice_off'],'len':s['len'],'sha256':hashlib.sha256(s['data']).hexdigest(),'data_b64':base64.b64encode(s['data']).decode()},ensure_ascii=False) for s in u_segs)+('\n' if u_segs else ''),encoding='utf-8')
    (rd2/'ble_notifications.jsonl').write_text('\n'.join(json.dumps({'seq':x['seq'],'mono_ns':x['mono_ns'],'rel_ns':x['mono_ns']-t1,'len':x['len'],'sha256':hashlib.sha256(x['data']).hexdigest(),'data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False) for x in ble_extra)+('\n' if ble_extra else ''),encoding='utf-8')
    ok_b2u=bool(wb.get('actual_write_len')==128 and an_b2u['length_equal'] and an_b2u['first_diff'] is None and len(u_tail)==0 and len(ble_extra_bytes)==0 and len(cap.errors_copy())==0)
    out['b2u']={'ok':ok_b2u,'sent_len':len(p2),'sent_sha256':sha256(p2),'write':wb,'got_len':len(u_all),'got_sha256':sha256(u_all),'compare':an_b2u,'tail_len':len(u_tail),'tail_sha256':sha256(u_tail),'ble_extra_len':len(ble_extra_bytes),'ble_extra_sha256':sha256(ble_extra_bytes),'segment_count':len(u_segs),'segment_lens':[s['len'] for s in u_segs],'raw_dir':str(rd2),'t_start_ns':t1,'wait_end_ns':t_end,'uart_capture_errors':cap.errors_copy()}
    rec2={'event':'byte_b2u','tag':tag,'phase_dir':phase_dir,**out['b2u']};(rd2/'round_record.json').write_text(json.dumps(rec2,ensure_ascii=False,indent=1),encoding='utf-8'); EV.add(**rec2)
    ok=bool(out['u2b']['ok'] and out['b2u']['ok'])
    return {'ok':ok,'u2b':out['u2b'],'b2u':out['b2u']}

async def main():
    c=None; uart=None; cap=None; failed=None; counter={'n':0}; shared_written=False; current_baud=None
    async def safe_stop_cap():
        nonlocal uart,cap
        await stop_uart_capture(cap,uart); cap=None; uart=None
    async def cleanup(reason):
        nonlocal c,shared_written
        try:
            if shared_written:
                st,body=await asyncio.to_thread(delete_shared_data); await asyncio.sleep(0.2)
                gst,attrs=await asyncio.to_thread(get_shared_attrs)
                EVCTL.add(event='cleanup_shared_delete',status=st,get_status=gst,attrs=attrs,ok=bool(gst==200 and attrs==[]))
                shared_written=False
        except Exception as e: EVCTL.add(event='cleanup_shared_error',error=f'{type(e).__name__}: {e}')
        try:
            if c is None or not c.cli.is_connected:
                try:
                    if c is not None: await c.close()
                except Exception: pass
                # wait/reconnect after possible reboot
                deadline=time.monotonic()+45; last=None
                while time.monotonic()<deadline:
                    counter['n']+=1
                    try:
                        addr=env('IOTHUB_BLE_ADDR',required=True); cli=BleakClient(addr,timeout=5); await cli.connect()
                        x=DiagBleClient(cli,addr); x.conn_gen=counter['n']; await cli.start_notify(CMD_TX,x._on_cmd); await cli.start_notify(DATA_TX,x._on_data); await asyncio.sleep(0.15); await x.login(); c=x; break
                    except Exception as e: last=f'{type(e).__name__}: {e}'; await asyncio.sleep(0.5)
                if c is None or not c.cli.is_connected: raise RuntimeError(f'cannot reconnect for restore: {last}')
            cfg=await c.v1('config.get',{'domains':['uart','datapipe','mqtt']},timeout=15); d=cfg.get('data') or {}; ua=d.get('uart') or {}; dp=d.get('datapipe') or {}; mq=d.get('mqtt') or {}
            cur_baud=ua.get('uart_baudrate')
            if cur_baud!=115200:
                EVCTL.add(event='cleanup_uart_restore_start',current_baud=cur_baud)
                await safe_stop_cap()
                mark=serial_size(); payload={"method":"config.set","params":{"id":"r11e-cleanup-115200","version":"1.0","cmd":"config.set","args":{"patch":{"uart_baudrate":115200,"uart_data_bits":8,"uart_stop_bits":1,"uart_parity_mode":"none"}}}}
                st,b,ms=await tb_twoway(payload,timeout=25); EVCTL.add(event='cleanup_uart_restore_set',http_status=st,response=mask_net(b))
                c,att,err=await reconnect_after_reboot(c,'cleanup_reconnect',counter,45.0)
                await wait_mqtt_ready(c,35)
                seg=serial_since(mark); info=save_serial_segment('cleanup_115200_serial.log',seg,'r11e-cleanup-115200')
                EVCTL.add(event='cleanup_uart_restored',reconnect_attempts=att,serial=info)
            # restore routes and TB backend if needed
            cfg=await c.v1('config.get',{'domains':['datapipe','mqtt']},timeout=15); d=cfg.get('data') or {}; dp=d.get('datapipe') or {}; mq=d.get('mqtt') or {}
            if not all((dp.get('saved') or {}).get(k)==v for k,v in ROUTE_WANT.items()):
                r=await c.v1('config.set',{'patch':ROUTE_WANT},timeout=20); EVCTL.add(event='cleanup_routes_set',response=mask(r),ok=bool(r.get('ok')))
            if not (mq.get('mqtt_backend')=='tb_selfhost' and mq.get('mqtt_port')==21883 and mq.get('mqtt_token_set') is True and mq.get('connected') is True):
                rt=await restore_tb(c); EVCTL.add(event='cleanup_tb_restore',**rt)
            cfgf=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20); df=cfgf.get('data') or {}
            rt=await get_uart_runtime(c); status=await c.v1('device.status',{},timeout=15); sd=status.get('data') or {}
            frame_ok,frame_reason=uart_matches_saved_active(df.get('uart') or {},rt.get('active'),115200,8,'none',1,'8N1')
            b=BASE['config']; bnet=b.get('network') or {}; bmq=b.get('mqtt') or {}
            net=df.get('network') or {}
            EVCTL.add(event='cleanup_readback',uart=df.get('uart'),uart_runtime={k:rt.get(k) for k in ('runtime_available','baudrate','active','driver_installed','last_apply_error')},uart_frame_ok=frame_ok,uart_frame_reason=frame_reason,datapipe=df.get('datapipe'),mqtt=mask_net(df.get('mqtt') or {}),status_mqtt=(sd.get('mqtt') or {}),network_match=all(net.get(k)==bnet.get(k) for k in NET_KEYS),mqtt_match=all((df.get('mqtt') or {}).get(k)==bmq.get(k) for k in ('mqtt_backend','mqtt_host','mqtt_port','mqtt_use_tls','mqtt_token_set')),reason=reason)
            EVCTL.add(event='cleanup_done',reason=reason)
        except Exception as e:
            EVCTL.add(event='cleanup_error',reason=reason,error=f'{type(e).__name__}: {e}')
    try:
        c=await open_diag('initial',counter); await check_identity(c,EVCTL)
        st0=await c.v1('device.status',{},timeout=15); d0=st0.get('data') or {}; up0=d0.get('uptime_ms'); reset0=d0.get('reset_reason')
        cfg0=await c.v1('config.get',{'domains':['mqtt','uart','datapipe','network']},timeout=20); dc0=cfg0.get('data') or {}
        rt0=await get_uart_runtime(c)
        ua0=dc0.get('uart') or {}; dp0=dc0.get('datapipe') or {}; mq0=dc0.get('mqtt') or {}; net0=dc0.get('network') or {}
        EV.add(event='pre_state',device_info=mask(await c.v1('device.info',{},timeout=10)),uptime_ms=up0,reset_reason=reset0,uart=ua0,uart_runtime={k:rt0.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},datapipe=dp0,mqtt=mask_net(mq0),network_selected={k:mask_net({k:net0.get(k)})[k] for k in ('net_mode','sta_use_static')})
        base=BASE['config']; bmq=base.get('mqtt') or {}; bnet=base.get('network') or {}
        route_ok=bool(dp0.get('saved')==ROUTE_WANT and dp0.get('effective')==ROUTE_WANT and dp0.get('loopback') is False)
        mq_ok=bool(mq0.get('mqtt_backend')=='tb_selfhost' and mq0.get('mqtt_port')==21883 and mq0.get('mqtt_use_tls') is False and mq0.get('mqtt_token_set') is True and (d0.get('mqtt') or {}).get('connected') is True)
        uart0_ok=bool(ua0.get('uart_baudrate')==115200 and ua0.get('uart_data_bits')==8 and ua0.get('uart_stop_bits')==1 and ua0.get('uart_parity_mode')=='none' and ua0.get('uart_rx_gpio')==18 and ua0.get('uart_tx_gpio')==17)
        frame0,frame0_reason=uart_matches_saved_active(ua0,rt0.get('active'),115200,8,'none',1,'8N1')
        rt0_ok=bool(rt0.get('runtime_available') and rt0.get('driver_installed') and frame0 and rt0.get('last_apply_error')=='')
        net0_ok=all(net0.get(k)==bnet.get(k) for k in NET_KEYS)
        stg0,attrs0=await asyncio.to_thread(get_shared_attrs)
        attrs0_empty=bool(stg0==200 and attrs0==[])
        pre_ok=bool(route_ok and mq_ok and uart0_ok and rt0_ok and net0_ok and attrs0_empty)
        EVCTL.add(event='preflight',route_ok=route_ok,mqtt_ok=mq_ok,uart_saved_ok=uart0_ok,uart_rt_ok=rt0_ok,uart_frame_reason=frame0_reason,network_match=net0_ok,attrs_http=stg0,attrs_initial=attrs0,attrs_empty=attrs0_empty,ok=pre_ok)
        if not pre_ok: raise RuntimeError('Stage E preflight baseline mismatch')
        # start UART cap at 115200 for pre-query/live attr unselected checks
        uart,cap,pre_u,pre_u_total=await start_uart_capture(115200); current_baud=115200
        EV.add(event='uart_capture_ready',baud=115200,pre_len=len(pre_u),pre_sha256=sha256(pre_u),pre_total=pre_u_total,errors=cap.errors_copy())
        if len(pre_u)!=0: raise RuntimeError(f'pre UART bytes at 115200: {len(pre_u)}')
        # TB wrapper queries
        tb_res={}
        q_info={"method":"device.info","params":{"id":"r11e-tb-info","version":"1.0","cmd":"device.info","args":{}}}
        st,b,ms,rec,mark,seg,sresp=await tb_call_logged('tb_rpc_device_info',q_info,EV,EVCTL)
        d=b.get('data') if isinstance(b,dict) else {}
        ok_info=bool(st==200 and isinstance(b,dict) and b.get('id')=='r11e-tb-info' and type(b.get('id')) is str and b.get('ok') is True and isinstance(d,dict) and d.get('device_id')==EXPECT_DEV and d.get('build_sha')==EXPECT_SHA and d.get('firmware')==EXPECT_VER and sresp)
        tb_res['device.info']=ok_info; EV.add(event='tb_rpc_device_info_verify',ok=ok_info,id_ok=bool(isinstance(b,dict) and b.get('id')=='r11e-tb-info' and type(b.get('id')) is str),identity_ok=bool(d.get('device_id')==EXPECT_DEV and d.get('build_sha')==EXPECT_SHA and d.get('firmware')==EXPECT_VER),serial_response_found=bool(sresp))
        q_cfg={"method":"config.get","params":{"id":"r11e-tb-cfg","version":"1.0","cmd":"config.get","args":{"domains":["datapipe","uart"]}}}
        st,b,ms,rec,mark,seg,sresp=await tb_call_logged('tb_rpc_config_get',q_cfg,EV,EVCTL)
        d=b.get('data') if isinstance(b,dict) else {}
        ok_cfg=bool(st==200 and isinstance(b,dict) and b.get('id')=='r11e-tb-cfg' and type(b.get('id')) is str and b.get('ok') is True and isinstance(d,dict) and (d.get('datapipe') or {}).get('saved')==ROUTE_WANT and (d.get('datapipe') or {}).get('effective')==ROUTE_WANT and (d.get('uart') or {}).get('uart_baudrate')==115200 and sresp)
        tb_res['config.get']=ok_cfg; EV.add(event='tb_rpc_config_get_verify',ok=ok_cfg,id_ok=bool(isinstance(b,dict) and b.get('id')=='r11e-tb-cfg' and type(b.get('id')) is str),datapipe_ok=bool((d.get('datapipe') or {}).get('saved')==ROUTE_WANT and (d.get('datapipe') or {}).get('effective')==ROUTE_WANT),uart_baud_ok=bool((d.get('uart') or {}).get('uart_baudrate')==115200),serial_response_found=bool(sresp))
        q_rt={"method":"uart.runtime","params":{"id":"r11e-tb-uart","version":"1.0","cmd":"uart.runtime","args":{}}}
        st,b,ms,rec,mark,seg,sresp=await tb_call_logged('tb_rpc_uart_runtime',q_rt,EV,EVCTL)
        d=b.get('data') if isinstance(b,dict) else {}
        ok_rt=bool(st==200 and isinstance(b,dict) and b.get('id')=='r11e-tb-uart' and type(b.get('id')) is str and b.get('ok') is True and isinstance(d,dict) and d.get('runtime_available') is True and d.get('driver_installed') is True and sresp)
        tb_res['uart.runtime']=ok_rt; EV.add(event='tb_rpc_uart_runtime_verify',ok=ok_rt,id_ok=bool(isinstance(b,dict) and b.get('id')=='r11e-tb-uart' and type(b.get('id')) is str),runtime_ok=bool(d.get('runtime_available') is True and d.get('driver_installed') is True),serial_response_found=bool(sresp))
        print('TB_RPC',tb_res,flush=True)
        if not all(tb_res.values()): raise RuntimeError(f'TB RPC failed {tb_res}')
        # Live shared attribute 96 B -> BLE
        c.clear_data(); ble_start=len(c.raw_notifs); u_start=cap.total_len(); t0=time.monotonic_ns()
        live=make_payload(96,'R11|E|TB|LIVE|',seed='r11etblive')
        stl,bl=await asyncio.to_thread(set_shared_data,live)
        wait_dl=t0+5_000_000_000; live_bytes=b''
        while time.monotonic_ns()<wait_dl:
            live_bytes=b''.join(x['data'] for x in c.raw_notifs[ble_start:])
            if len(live_bytes)>=len(live): break
            await asyncio.sleep(0.001)
        await asyncio.sleep(0.15)
        ble_buf_live=c.take_data(); ble_end=len(c.raw_notifs)
        live_round=list(c.raw_notifs[ble_start:ble_end]); live_bytes=b''.join(x['data'] for x in live_round)
        live_an=analyze_pair(live,live_bytes)
        u_live,u_live_total=cap.slice_from(u_start); u_live_segs=cap.slice_segs(u_start,u_live_total)
        live_ok=bool(stl==200 and live_an['length_equal'] and live_an['first_diff'] is None and len(u_live)==0 and ble_buf_live==live_bytes)
        # capture raw
        rd=RAW/'live_attr'; rd.mkdir(parents=True,exist_ok=True)
        (rd/'sent_live.bin').write_bytes(live); (rd/'ble_received.bin').write_bytes(live_bytes); (rd/'ble_buffer.bin').write_bytes(ble_buf_live); (rd/'uart_unselected.bin').write_bytes(u_live)
        (rd/'ble_notifications.jsonl').write_text('\n'.join(json.dumps({'seq':x['seq'],'mono_ns':x['mono_ns'],'rel_ns':x['mono_ns']-t0,'len':x['len'],'sha256':hashlib.sha256(x['data']).hexdigest(),'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen'],'data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False) for x in live_round)+('\n' if live_round else ''),encoding='utf-8')
        (rd/'uart_read_segments.jsonl').write_text('\n'.join(json.dumps({'mono_ns':s['mono_ns'],'len':s['len'],'sha256':hashlib.sha256(s['data']).hexdigest(),'data_b64':base64.b64encode(s['data']).decode()},ensure_ascii=False) for s in u_live_segs)+('\n' if u_live_segs else ''),encoding='utf-8')
        rec={'event':'tb_live_shared_data','http_status':stl,'sent_len':len(live),'sent_sha256':sha256(live),'got_len':len(live_bytes),'got_sha256':sha256(live_bytes),'compare':live_an,'notify_count':len(live_round),'notify_lens':[x['len'] for x in live_round],'unselected_uart_len':len(u_live),'ble_buffer_equals_callback':bool(ble_buf_live==live_bytes),'ok':live_ok,'raw_dir':str(rd)}; (rd/'round_record.json').write_text(json.dumps(rec,ensure_ascii=False,indent=1),encoding='utf-8'); EV.add(**rec)
        shared_written=True
        std,bd=await asyncio.to_thread(delete_shared_data); await asyncio.sleep(0.3); extra_del=c.take_data(); stg2,attrs2=await asyncio.to_thread(get_shared_attrs)
        clean_ok=bool(std in (200,204) and stg2==200 and attrs2==[] and len(extra_del)==0)
        shared_written=False
        EV.add(event='tb_live_shared_delete',delete_status=std,shared_after=attrs2,extra_ble_after_delete=len(extra_del),ok=clean_ok)
        print('TB_LIVE',live_ok,'clean',clean_ok,'got',len(live_bytes),flush=True)
        if not (live_ok and clean_ok): raise RuntimeError(f'live shared attr failed live={live_ok} clean={clean_ok}')
        await safe_stop_cap(); current_baud=None
        # 19200 config.set via TB wrapper
        st_before_r=await c.v1('device.status',{},timeout=15); up_before_r=(st_before_r.get('data') or {}).get('uptime_ms')
        p_set={"method":"config.set","params":{"id":"r11e-set19200","version":"1.0","cmd":"config.set","args":{"patch":{"uart_baudrate":19200,"uart_data_bits":8,"uart_stop_bits":1,"uart_parity_mode":"none"}}}}
        mark1=serial_size(); st,b,ms,rec,mark,seg,sresp=await tb_call_logged('uart_set_19200',p_set,EV,EVCTL,timeout=25)
        d=b.get('data') if isinstance(b,dict) else None
        id_ok=bool(isinstance(b,dict) and b.get('id')=='r11e-set19200' and type(b.get('id')) is str)
        fields_ok=bool(isinstance(d,dict) and d.get('effect')=='reboot' and d.get('saved') is True and d.get('applied') is False and d.get('restart_required') is True)
        set_ok=bool(st==200 and isinstance(b,dict) and b.get('ok') is True and id_ok and fields_ok and sresp)
        EV.add(event='uart_set_19200_verify',ok=set_ok,id_ok=id_ok,fields_ok=fields_ok,serial_response_found=bool(sresp))
        if not set_ok: raise RuntimeError(f'set 19200 response validation failed st={st} body={mask_net(b)}')
        c,att,err=await reconnect_after_reboot(c,'reboot19200',counter)
        await wait_mqtt_ready(c,35)
        seg1=serial_since(mark1); ser1=save_serial_segment('reboot_19200_serial.log',seg1,'r11e-set19200')
        await check_identity(c,EVCTL)
        st1=await c.v1('device.status',{},timeout=15); d1=st1.get('data') or {}; up1=d1.get('uptime_ms'); reset1=d1.get('reset_reason')
        info1=await c.v1('device.info',{},timeout=10)
        cfg1=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20); dc1=cfg1.get('data') or {}
        ua1=dc1.get('uart') or {}; dp1=dc1.get('datapipe') or {}; mq1=dc1.get('mqtt') or {}
        rt1=await get_uart_runtime(c)
        frame1,reason1=uart_matches_saved_active(ua1,rt1.get('active'),19200,8,'none',1,'8N1')
        rt1_ok=bool(rt1.get('runtime_available') and rt1.get('driver_installed') and rt1.get('active') and frame1 and rt1.get('last_apply_error')=='')
        cfg1_ok=bool(ua1.get('uart_baudrate')==19200 and ua1.get('uart_data_bits')==8 and ua1.get('uart_stop_bits')==1 and ua1.get('uart_parity_mode')=='none' and ua1.get('uart_rx_gpio')==18 and ua1.get('uart_tx_gpio')==17)
        id1_ok=bool(info1.get('ok') and (info1.get('data') or {}).get('device_id')==EXPECT_DEV and (info1.get('data') or {}).get('build_sha')==EXPECT_SHA and (info1.get('data') or {}).get('firmware')==EXPECT_VER)
        routes1_ok=bool(dp1.get('saved')==ROUTE_WANT and dp1.get('effective')==ROUTE_WANT and dp1.get('loopback') is False)
        reboot1_ok=bool(up1 is not None and up_before_r is not None and up1<up_before_r and ser1['reply_before_reboot'] and ser1['boot_first_idx'] is not None)
        rec1={'event':'reboot_19200','reconnect_attempts':att,'uptime_before':up_before_r,'uptime_after':up1,'rebooted':bool(up1 is not None and up_before_r is not None and up1<up_before_r),'reset_reason_after':reset1,'identity':mask(info1),'id_ok':id1_ok,'uart':ua1,'uart_runtime':{k:rt1.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},'uart_frame_ok':frame1,'uart_frame_reason':reason1,'rt_ok':rt1_ok,'cfg_ok':cfg1_ok,'datapipe':dp1,'routes_ok':routes1_ok,'mqtt_connected':(d1.get('mqtt') or {}).get('connected'),'serial_segment':ser1,'ok':bool(reboot1_ok and id1_ok and cfg1_ok and rt1_ok and routes1_ok)}
        EV.add(**rec1); print('REBOOT1',rec1['ok'],'up',up_before_r,'->',up1,'frame',frame1,reason1,'reply_before',ser1['reply_before_reboot'],'boots',len(ser1['boot_markers']),flush=True)
        if not rec1['ok']: raise RuntimeError('post-reboot 19200 validation failed')
        # TB readback after reboot1
        q1={"method":"config.get","params":{"id":"r11e-19200-read","version":"1.0","cmd":"config.get","args":{"domains":["uart","datapipe"]}}}
        st,b,ms,rec,mark,seg,sresp=await tb_call_logged('post_reboot_tb_readback_19200',q1,EV,EVCTL)
        bq_uart=((b or {}).get('data') or {}).get('uart') if isinstance(b,dict) else None
        tb_read1_ok=bool(st==200 and isinstance(b,dict) and b.get('id')=='r11e-19200-read' and b.get('ok') is True and bq_uart==ua1 and sresp)
        EV.add(event='tb_readback_19200_verify',tb_read_ok=tb_read1_ok)
        if not tb_read1_ok: raise RuntimeError('TB readback after 19200 reboot failed')
        # host UART at 19200 + byte bidirectional
        uart,cap,pre_u,pre_u_total=await start_uart_capture(19200); current_baud=19200
        EV.add(event='uart_capture_ready',baud=19200,pre_len=len(pre_u),pre_sha256=sha256(pre_u),errors=cap.errors_copy())
        if len(pre_u)!=0: raise RuntimeError(f'pre UART bytes at 19200: {len(pre_u)}')
        b192=await byte_bidir(c,cap,uart,'19200','baud19200'); print('BYTES19200',b192['ok'],b192['u2b']['got_len'],b192['b2u']['got_len'],flush=True)
        EV.add(event='uart_bytes_19200_summary',ok=b192['ok']); EVCTL.add(event='uart_bytes_19200_summary',ok=b192['ok'])
        if not b192['ok']: raise RuntimeError('19200 byte bidirectional failed')
        # duplicate 19200 should effect=none no reboot
        up_before_d=(await c.v1('device.status',{},timeout=15)).get('data',{}).get('uptime_ms'); reset_before_d=(await c.v1('device.status',{},timeout=15)).get('data',{}).get('reset_reason')
        p_dup={"method":"config.set","params":{"id":"r11e-dup19200","version":"1.0","cmd":"config.set","args":{"patch":{"uart_baudrate":19200,"uart_data_bits":8,"uart_stop_bits":1,"uart_parity_mode":"none"}}}}
        markd=serial_size(); st,b,ms,rec,mark,seg,sresp=await tb_call_logged('duplicate_19200',p_dup,EV,EVCTL,timeout=20)
        dd=b.get('data') if isinstance(b,dict) else None
        dup_resp_ok=bool(st==200 and isinstance(b,dict) and b.get('id')=='r11e-dup19200' and b.get('ok') is True and isinstance(dd,dict) and dd.get('effect')=='none' and dd.get('saved') is True and dd.get('restart_required') is False and sresp)
        u_before_dup=cap.total_len(); ble_before_dup=len(c.raw_notifs)
        await asyncio.sleep(3.0)
        st_after=await c.v1('device.status',{},timeout=15); da=st_after.get('data') or {}; up_after_d=da.get('uptime_ms'); reset_after_d=da.get('reset_reason')
        segd=serial_since(markd); boot_markers_d=sum(1 for l in segd.splitlines() if BOOT_RE.search(l))
        u_dup,u_dup_total=cap.slice_from(u_before_dup); ble_dup=list(c.raw_notifs[ble_before_dup:])
        no_reboot_dup=bool(c.cli.is_connected and up_before_d is not None and up_after_d is not None and up_after_d>up_before_d and reset_after_d==reset_before_d and boot_markers_d==0)
        rt_dup=await get_uart_runtime(c)
        dup_ok=bool(dup_resp_ok and no_reboot_dup and len(u_dup)==0 and len(ble_dup)==0 and rt_dup.get('active') and abs(rt_dup['active'].get('baudrate',0)-19200)<=384)
        EV.add(event='duplicate_19200_verify',dup_ok=dup_ok,no_reboot=no_reboot_dup,uptime_before=up_before_d,uptime_after=up_after_d,reset_before=reset_before_d,reset_after=reset_after_d,serial_boot_markers=boot_markers_d,uart_bytes_during=len(u_dup),ble_notifications_during=len(ble_dup),uart_active=rt_dup.get('active'))
        print('DUP19200',dup_ok,'no_reboot',no_reboot_dup,'up',up_before_d,'->',up_after_d,'boots',boot_markers_d,flush=True)
        if not dup_ok: raise RuntimeError('duplicate 19200 validation failed')
        # restore 115200 via TB wrapper
        await stop_uart_capture(cap,uart); cap=None; uart=None; current_baud=None
        st_pre_r=await c.v1('device.status',{},timeout=15); up_pre_restore=(st_pre_r.get('data') or {}).get('uptime_ms')
        p_restore={"method":"config.set","params":{"id":"r11e-restore115200","version":"1.0","cmd":"config.set","args":{"patch":{"uart_baudrate":115200,"uart_data_bits":8,"uart_stop_bits":1,"uart_parity_mode":"none"}}}}
        mark2=serial_size(); st,b,ms,rec,mark,seg,sresp=await tb_call_logged('restore_uart_set',p_restore,EV,EVCTL,timeout=25)
        dr=b.get('data') if isinstance(b,dict) else None
        restore_set_ok=bool(st==200 and isinstance(b,dict) and b.get('id')=='r11e-restore115200' and b.get('ok') is True and isinstance(dr,dict) and dr.get('effect')=='reboot' and dr.get('saved') is True and dr.get('applied') is False and dr.get('restart_required') is True and sresp)
        EV.add(event='restore_uart_set_verify',ok=restore_set_ok,id_ok=bool(isinstance(b,dict) and b.get('id')=='r11e-restore115200'),fields_ok=bool(isinstance(dr,dict) and dr.get('effect')=='reboot' and dr.get('saved') is True and dr.get('applied') is False and dr.get('restart_required') is True),serial_response_found=bool(sresp))
        if not restore_set_ok: raise RuntimeError(f'restore 115200 config.set failed {mask_net(b)}')
        c,att2,err2=await reconnect_after_reboot(c,'reboot115200',counter)
        await wait_mqtt_ready(c,35)
        seg2=serial_since(mark2); ser2=save_serial_segment('reboot_115200_serial.log',seg2,'r11e-restore115200')
        await check_identity(c,EVCTL)
        st2=await c.v1('device.status',{},timeout=15); d2=st2.get('data') or {}; up2=d2.get('uptime_ms'); reset2=d2.get('reset_reason')
        info2=await c.v1('device.info',{},timeout=10)
        cfg2=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20); dc2=cfg2.get('data') or {}
        ua2=dc2.get('uart') or {}; dp2=dc2.get('datapipe') or {}; mq2=dc2.get('mqtt') or {}; net2=dc2.get('network') or {}
        rt2=await get_uart_runtime(c)
        frame2,reason2=uart_matches_saved_active(ua2,rt2.get('active'),115200,8,'none',1,'8N1')
        rt2_ok=bool(rt2.get('runtime_available') and rt2.get('driver_installed') and rt2.get('active') and frame2 and rt2.get('last_apply_error')=='')
        uart_saved_match=bool(ua2==ua0)
        routes2_ok=bool(dp2.get('saved')==ROUTE_WANT and dp2.get('effective')==ROUTE_WANT and dp2.get('loopback') is False)
        mq2_match=bool(all(mq2.get(k)==bmq.get(k) for k in ('mqtt_backend','mqtt_host','mqtt_port','mqtt_use_tls','mqtt_token_set')))
        net2_match=bool(all(net2.get(k)==bnet.get(k) for k in NET_KEYS))
        id2_ok=bool(info2.get('ok') and (info2.get('data') or {}).get('device_id')==EXPECT_DEV and (info2.get('data') or {}).get('build_sha')==EXPECT_SHA and (info2.get('data') or {}).get('firmware')==EXPECT_VER)
        reboot2_ok=bool(up2 is not None and up_pre_restore is not None and up2<up_pre_restore and ser2['reply_before_reboot'] and ser2['boot_first_idx'] is not None)
        rec2={'event':'reboot_115200','reconnect_attempts':att2,'uptime_before':up_pre_restore,'uptime_after':up2,'rebooted':bool(up2 is not None and up_pre_restore is not None and up2<up_pre_restore),'reset_reason_after':reset2,'identity':mask(info2),'id_ok':id2_ok,'uart':ua2,'uart_runtime':{k:rt2.get(k) for k in ('runtime_available','baudrate','data_bits','stop_bits','parity','frame','active','driver_installed','last_apply_error')},'uart_frame_ok':frame2,'uart_frame_reason':reason2,'rt_ok':rt2_ok,'uart_saved_match_pre':uart_saved_match,'datapipe':dp2,'routes_ok':routes2_ok,'mqtt_match':mq2_match,'network_match':net2_match,'mqtt_connected':(d2.get('mqtt') or {}).get('connected'),'serial_segment':ser2,'ok':bool(reboot2_ok and id2_ok and rt2_ok and uart_saved_match and routes2_ok and mq2_match and net2_match and ser2['reply_before_reboot'])}
        EV.add(**rec2); print('REBOOT2',rec2['ok'],'up',up_pre_restore,'->',up2,'frame',frame2,reason2,'reply_before',ser2['reply_before_reboot'],'routes',routes2_ok,'mqtt/net',mq2_match,net2_match,flush=True)
        if not rec2['ok']: raise RuntimeError('post-restore 115200 validation failed')
        q2={"method":"config.get","params":{"id":"r11e-restored-read","version":"1.0","cmd":"config.get","args":{"domains":["uart","datapipe"]}}}
        st,b,ms,rec,mark,seg,sresp=await tb_call_logged('restored_tb_readback',q2,EV,EVCTL)
        bq2_uart=((b or {}).get('data') or {}).get('uart') if isinstance(b,dict) else None
        tb_read2_ok=bool(st==200 and isinstance(b,dict) and b.get('id')=='r11e-restored-read' and b.get('ok') is True and bq2_uart==ua2 and sresp)
        EV.add(event='tb_readback_115200_verify',tb_read_ok=tb_read2_ok)
        if not tb_read2_ok: raise RuntimeError('TB readback restored failed')
        uart,cap,pre_u,pre_u_total=await start_uart_capture(115200); current_baud=115200
        EV.add(event='uart_capture_ready',baud=115200,phase='restored',pre_len=len(pre_u),pre_sha256=sha256(pre_u),errors=cap.errors_copy())
        if len(pre_u)!=0: raise RuntimeError(f'pre UART bytes restored 115200: {len(pre_u)}')
        b115=await byte_bidir(c,cap,uart,'115200restored','restored115200'); print('BYTES115200',b115['ok'],b115['u2b']['got_len'],b115['b2u']['got_len'],flush=True)
        EV.add(event='uart_bytes_115200_restored_summary',ok=b115['ok'])
        if not b115['ok']: raise RuntimeError('restored 115200 byte bidirectional failed')
        await stop_uart_capture(cap,uart); cap=None; uart=None; current_baud=None
        stg3,attrs3=await asyncio.to_thread(get_shared_attrs)
        st3=await c.v1('device.status',{},timeout=15); d3=st3.get('data') or {}
        final_ok=bool(id2_ok and rt2_ok and uart_saved_match and routes2_ok and mq2_match and net2_match and (d3.get('mqtt') or {}).get('connected') is True and stg3==200 and attrs3==[])
        EV.add(event='final_state',device_info=mask(info2),id_ok=id2_ok,uart_saved=ua2,uart_runtime_ok=rt2_ok,uart_frame_reason=reason2,routes=dp2,routes_ok=routes2_ok,mqtt_match=mq2_match,network_match=net2_match,shared_attrs_status=stg3,shared_attrs=attrs3,shared_attrs_empty=bool(attrs3==[]),mqtt_connected=(d3.get('mqtt') or {}).get('connected'),uptime_ms=d3.get('uptime_ms'),reset_reason=d3.get('reset_reason'),overall_ok=final_ok)
        overall=bool(final_ok and all(tb_res.values()) and live_ok and clean_ok and rec1['ok'] and tb_read1_ok and b192['ok'] and dup_ok and rec2['ok'] and tb_read2_ok and b115['ok'])
        EVCTL.add(event='summary',phase='E_TB_remote_uart_round11',overall_ok=overall,tb_queries=tb_res,live_shared_attr_ok=live_ok,delete_clean_ok=clean_ok,reboot_19200_ok=rec1['ok'],bytes_19200_ok=b192['ok'],duplicate_19200_ok=dup_ok,reboot_115200_ok=rec2['ok'],bytes_115200_ok=b115['ok'],final_ok=final_ok,failed=failed is not None)
        print('SUMMARY',json.dumps({'overall_ok':overall,'tb_queries':tb_res,'live':live_ok,'reboot1':rec1['ok'],'b192':b192['ok'],'dup':dup_ok,'reboot2':rec2['ok'],'b115':b115['ok'],'final':final_ok},ensure_ascii=False),flush=True)
        return overall
    except Exception as e:
        failed={'event':'exception','error':f'{type(e).__name__}: {e}','traceback':traceback.format_exc()}; EVCTL.add(**failed); print('EXCEPTION',failed['error'],flush=True); traceback.print_exc(); return False
    finally:
        await safe_stop_cap()
        await cleanup('script_end')
        if c is not None:
            try: await c.close()
            except Exception: pass
ok=asyncio.run(main()); sys.exit(0 if ok else 2)
