import asyncio, sys, json, time, hashlib, base64, re, os, traceback
from pathlib import Path
from bleak import BleakClient
sys.path.insert(0, '/tmp/dp07c-rc-20261220')
from dp07a_lib import *

EV=Evidence('/tmp/dp07c-rc-20261220/evidence/stageD_rounds_rc.jsonl', reset=True)
EVCTL=Evidence('/tmp/dp07c-rc-20261220/evidence/stageD_control_rc.jsonl', reset=True)
RAW=Path('/tmp/dp07c-rc-20261220/evidence/stageD_raw'); RAW.mkdir(parents=True,exist_ok=True)
BASE=json.loads(Path('/tmp/dp07c-rc-20261220/state/baseline.json').read_text())
ROUTE_WANT={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}
NET_KEYS=['net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2']
BOOT_RE=re.compile(r'rst:0x|ESP-ROM:esp32|app_init: App version:|boot: Loaded app from partition')

def redact_macs(s):
    s=re.sub(r'(?i)(?<![0-9a-f])([0-9a-f]{2}:){5}[0-9a-f]{2}(?![0-9a-f])','<mac>',s)
    s=re.sub(r'(?i)iothub-[0-9a-f]{12}','iothub-<mac>',s)
    return s
class DiagBleClient(BleClient):
    def __init__(self, cli, address):
        super().__init__(cli, address); self.raw_notifs=[]; self.conn_gen=0
async def tb_twoway(payload,timeout=25):
    uuid=env('IOTHUB_TB_DEVICE_UUID',required=True); t0=time.monotonic()
    st,b=await asyncio.to_thread(http_json,'POST',tb_base()+f'/api/rpc/twoway/{uuid}',body=payload,headers={**tb_headers(),'Content-Type':'application/json'},timeout=timeout)
    return st,b,round((time.monotonic()-t0)*1000,1)
def scan_serial_segment(seg,want_id):
    lines=seg.splitlines(); rpc=[]; boots=[]
    want=str(want_id); id_pat=re.compile(r'"id"\s*:\s*"'+re.escape(want)+r'"')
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
async def tb_call(event_name,payload,timeout=25.0):
    mark=serial_size(); st,b,ms=await tb_twoway(payload,timeout=timeout)
    want=payload.get('params',{}).get('id')
    sresp,seg=await wait_serial_rpc(mark,want,15.0) if want else (None,'')
    rec={'event':event_name+'__call','request':mask(payload),'http_status':st,'elapsed_ms':ms,'response':mask_net(b) if isinstance(b,dict) else str(b)[:300],'serial_response':sresp,'serial_response_found':bool(sresp)}
    EV.add(**rec)
    return st,b,ms,mark,seg,sresp
async def wait_mqtt_ready(c,timeout=35.0):
    t0=time.monotonic(); last=None
    while time.monotonic()-t0<timeout:
        st=await c.v1('device.status',{},timeout=10); last=st; d=st.get('data') or {}
        if (d.get('mqtt') or {}).get('connected') is True and (d.get('network') or {}).get('sta_has_ip') is True: return st
        await asyncio.sleep(0.5)
    raise TimeoutError(f'MQTT not ready: {mask(last)}')
async def open_diag(label,counter):
    counter['n']+=1
    addr=env('IOTHUB_BLE_ADDR',required=True); cli=BleakClient(addr,timeout=15); await cli.connect()
    x=DiagBleClient(cli,addr); x.conn_gen=counter['n']
    await cli.start_notify(CMD_TX,x._on_cmd); await cli.start_notify(DATA_TX,x._on_data); await asyncio.sleep(0.15); await x.login(); await x.login()
    EVCTL.add(event='ble_session_open',label=label,conn_gen=counter['n'],subscription_generation=x.subscription_generation)
    return x
async def reconnect_after_reboot(old_c,label,counter,max_wait=45.0):
    t0=time.monotonic()
    while time.monotonic()-t0<8.0 and old_c is not None and old_c.cli.is_connected: await asyncio.sleep(0.1)
    still=bool(old_c is not None and old_c.cli.is_connected)
    try:
        if old_c is not None: await old_c.close()
    except Exception: pass
    if still: raise RuntimeError('old BLE connection did not drop within 8s after config.set')
    deadline=time.monotonic()+max_wait; attempts=0; last=None
    while time.monotonic()<deadline:
        attempts+=1; counter['n']+=1
        try:
            addr=env('IOTHUB_BLE_ADDR',required=True); cli=BleakClient(addr,timeout=5); await cli.connect()
            x=DiagBleClient(cli,addr); x.conn_gen=counter['n']; await cli.start_notify(CMD_TX,x._on_cmd); await cli.start_notify(DATA_TX,x._on_data); await asyncio.sleep(0.15); await x.login()
            EVCTL.add(event='ble_session_open',label=label,conn_gen=counter['n'],subscription_generation=x.subscription_generation,reconnect_attempts=attempts)
            return x,attempts,None
        except Exception as e:
            last=f'{type(e).__name__}: {e}'; await asyncio.sleep(0.4)
    raise RuntimeError(f'reconnect failed ({attempts}): {last}')
def save_serial(rdname,seg,want_id):
    lines=[redact_macs(l) for l in seg.splitlines()]
    p=RAW/rdname; p.write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
    rpc,boots=scan_serial_segment(seg,want_id)
    return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'line_count':len(lines),'boot_markers':boots,'boot_first_idx':(boots[0]['idx'] if boots else None),'serial_rpc':rpc,'reply_before_reboot':bool(rpc and boots and rpc[0]['idx']<boots[0]['idx'])}

async def main():
    c=None; counter={'n':0}; failed=None
    async def cleanup(reason):
        nonlocal c
        try:
            if c is None or not c.cli.is_connected:
                deadline=time.monotonic()+45; last=None
                while time.monotonic()<deadline:
                    counter['n']+=1
                    try:
                        addr=env('IOTHUB_BLE_ADDR',required=True); cli=BleakClient(addr,timeout=5); await cli.connect()
                        x=DiagBleClient(cli,addr); x.conn_gen=counter['n']; await cli.start_notify(CMD_TX,x._on_cmd); await cli.start_notify(DATA_TX,x._on_data); await asyncio.sleep(0.15); await x.login(); c=x; break
                    except Exception as e: last=f'{type(e).__name__}: {e}'; await asyncio.sleep(0.5)
                if c is None or not c.cli.is_connected: raise RuntimeError(f'cannot reconnect cleanup: {last}')
            cfg=await c.v1('config.get',{'domains':['uart','datapipe','mqtt']},timeout=15); d=cfg.get('data') or {}; ua=d.get('uart') or {}; dp=d.get('datapipe') or {}; mq=d.get('mqtt') or {}
            if ua.get('uart_baudrate')!=115200:
                EVCTL.add(event='cleanup_uart_restore_start',current_baud=ua.get('uart_baudrate'))
                mark=serial_size(); payload={"method":"config.set","params":{"id":"rc-d-cleanup-115200","version":"1.0","cmd":"config.set","args":{"patch":{"uart_baudrate":115200,"uart_data_bits":8,"uart_stop_bits":1,"uart_parity_mode":"none"}}}}
                st,b,ms=await tb_twoway(payload); EVCTL.add(event='cleanup_uart_restore_set',http_status=st,response=mask_net(b))
                c,att,err=await reconnect_after_reboot(c,'cleanup_reconnect',counter,45.0); await wait_mqtt_ready(c,35)
                save_serial('cleanup_115200_serial.log',serial_since(mark),'rc-d-cleanup-115200')
            cfg=await c.v1('config.get',{'domains':['datapipe','mqtt']},timeout=15); d=cfg.get('data') or {}; dp=d.get('datapipe') or {}; mq=d.get('mqtt') or {}
            if not all((dp.get('saved') or {}).get(k)==v for k,v in ROUTE_WANT.items()):
                r=await c.v1('config.set',{'patch':ROUTE_WANT},timeout=20); EVCTL.add(event='cleanup_routes_set',response=mask(r),ok=bool(r.get('ok')))
            bmq=BASE['config'].get('mqtt') or {}
            if not all(mq.get(k)==bmq.get(k) for k in ('mqtt_backend','mqtt_host','mqtt_port','mqtt_use_tls','mqtt_token_set')):
                rt=await restore_tb(c); EVCTL.add(event='cleanup_tb_restore',**rt)
            cfgf=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20); df=cfgf.get('data') or {}
            rt=await get_uart_runtime(c); status=await c.v1('device.status',{},timeout=15); sd=status.get('data') or {}
            frame_ok,frame_reason=uart_matches_saved_active(df.get('uart') or {},rt.get('active'),115200,8,'none',1,'8N1')
            bnet=BASE['config'].get('network') or {}; net=df.get('network') or {}
            EVCTL.add(event='cleanup_readback',uart=df.get('uart'),uart_runtime={k:rt.get(k) for k in ('runtime_available','baudrate','active','driver_installed','last_apply_error')},uart_frame_ok=frame_ok,datapipe=df.get('datapipe'),mqtt=mask_net(df.get('mqtt') or {}),status_mqtt=(sd.get('mqtt') or {}),network_match=all(net.get(k)==bnet.get(k) for k in NET_KEYS),mqtt_match=all((df.get('mqtt') or {}).get(k)==bmq.get(k) for k in ('mqtt_backend','mqtt_host','mqtt_port','mqtt_use_tls','mqtt_token_set')),reason=reason)
            EVCTL.add(event='cleanup_done',reason=reason)
        except Exception as e:
            EVCTL.add(event='cleanup_error',reason=reason,error=f'{type(e).__name__}: {e}')
    try:
        c=await open_diag('initial',counter); await check_identity(c,EVCTL)
        st0=await c.v1('device.status',{},timeout=15); d0=st0.get('data') or {}
        cfg0=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20); dc0=cfg0.get('data') or {}
        ua0=dc0.get('uart') or {}; dp0=dc0.get('datapipe') or {}; mq0=dc0.get('mqtt') or {}; net0=dc0.get('network') or {}; rt0=await get_uart_runtime(c)
        frame0,reason0=uart_matches_saved_active(ua0,rt0.get('active'),115200,8,'none',1,'8N1'); rt0_ok=bool(rt0.get('runtime_available') and rt0.get('driver_installed') and rt0.get('active') and frame0 and rt0.get('last_apply_error')=='')
        bcfg=BASE['config']; bmq=bcfg.get('mqtt') or {}; bua=bcfg.get('uart') or {}; bnet=bcfg.get('network') or {}
        uuid=env('IOTHUB_TB_DEVICE_UUID',required=True); stg0,attrs0=tb_request('GET',f'/api/plugins/telemetry/DEVICE/{uuid}/values/attributes/SHARED_SCOPE')
        pre_ok=bool(dp0.get('saved')==ROUTE_WANT and dp0.get('effective')==ROUTE_WANT and dp0.get('loopback') is False and ua0==bua and rt0_ok and all(mq0.get(k)==bmq.get(k) for k in ('mqtt_backend','mqtt_host','mqtt_port','mqtt_use_tls','mqtt_token_set')) and (d0.get('mqtt') or {}).get('connected') is True and all(net0.get(k)==bnet.get(k) for k in NET_KEYS) and stg0==200 and attrs0==[])
        EVCTL.add(event='preflight',uart=ua0,uart_runtime={k:rt0.get(k) for k in ('runtime_available','baudrate','active','driver_installed','last_apply_error')},uart_frame_ok=frame0,uart_frame_reason=reason0,routes=dp0,mqtt=mask_net(mq0),mqtt_connected=(d0.get('mqtt') or {}).get('connected'),network_match=all(net0.get(k)==bnet.get(k) for k in NET_KEYS),shared_attrs_status=stg0,shared_attrs=attrs0,ok=pre_ok)
        if not pre_ok: raise RuntimeError('Stage D preflight baseline mismatch')
        # TB wrapper read-only queries: route/config, uart runtime, identity
        q_cfg={"method":"config.get","params":{"id":"rc-d-cfg","version":"1.0","cmd":"config.get","args":{"domains":["datapipe","uart"]}}}
        st,b,ms,mark,seg,sresp=await tb_call('tb_config_get',q_cfg)
        d=b.get('data') if isinstance(b,dict) else {}
        cfg_q_ok=bool(st==200 and isinstance(b,dict) and b.get('id')=='rc-d-cfg' and type(b.get('id')) is str and b.get('ok') is True and isinstance(d,dict) and (d.get('datapipe') or {}).get('saved')==ROUTE_WANT and (d.get('datapipe') or {}).get('effective')==ROUTE_WANT and (d.get('datapipe') or {}).get('loopback') is False and (d.get('uart') or {}).get('uart_baudrate')==115200 and sresp)
        EV.add(event='tb_route_query_verify',ok=cfg_q_ok,id_ok=bool(isinstance(b,dict) and b.get('id')=='rc-d-cfg' and type(b.get('id')) is str),datapipe_ok=bool((d.get('datapipe') or {}).get('saved')==ROUTE_WANT and (d.get('datapipe') or {}).get('effective')==ROUTE_WANT and (d.get('datapipe') or {}).get('loopback') is False),uart115200_ok=bool((d.get('uart') or {}).get('uart_baudrate')==115200),serial_response_found=bool(sresp))
        q_rt={"method":"uart.runtime","params":{"id":"rc-d-rt","version":"1.0","cmd":"uart.runtime","args":{}}}
        st,b,ms,mark,seg,sresp=await tb_call('tb_uart_runtime',q_rt)
        d=b.get('data') if isinstance(b,dict) else {}
        rt_q_ok=bool(st==200 and isinstance(b,dict) and b.get('id')=='rc-d-rt' and type(b.get('id')) is str and b.get('ok') is True and isinstance(d,dict) and d.get('runtime_available') is True and d.get('driver_installed') is True and sresp)
        EV.add(event='tb_uart_runtime_verify',ok=rt_q_ok,id_ok=bool(isinstance(b,dict) and b.get('id')=='rc-d-rt' and type(b.get('id')) is str),runtime_ok=bool(d.get('runtime_available') is True and d.get('driver_installed') is True),serial_response_found=bool(sresp))
        q_info={"method":"device.info","params":{"id":"rc-d-info","version":"1.0","cmd":"device.info","args":{}}}
        st,b,ms,mark,seg,sresp=await tb_call('tb_device_info',q_info)
        d=b.get('data') if isinstance(b,dict) else {}
        info_q_ok=bool(st==200 and isinstance(b,dict) and b.get('id')=='rc-d-info' and type(b.get('id')) is str and b.get('ok') is True and isinstance(d,dict) and d.get('device_id')==EXPECT_DEV and d.get('build_sha')==EXPECT_SHA and d.get('firmware')==EXPECT_VER and sresp)
        EV.add(event='tb_device_info_verify',ok=info_q_ok,id_ok=bool(isinstance(b,dict) and b.get('id')=='rc-d-info' and type(b.get('id')) is str),identity_ok=bool(d.get('device_id')==EXPECT_DEV and d.get('build_sha')==EXPECT_SHA and d.get('firmware')==EXPECT_VER),serial_response_found=bool(sresp))
        print('TB_QUERIES',{'cfg':cfg_q_ok,'rt':rt_q_ok,'info':info_q_ok},flush=True)
        if not (cfg_q_ok and rt_q_ok and info_q_ok): raise RuntimeError('TB read-only query failed')
        # set 19200 via TB wrapper
        st_before=await c.v1('device.status',{},timeout=15); up_before=(st_before.get('data') or {}).get('uptime_ms'); reset_before=(st_before.get('data') or {}).get('reset_reason')
        p_set={"method":"config.set","params":{"id":"rc-d-set19200","version":"1.0","cmd":"config.set","args":{"patch":{"uart_baudrate":19200,"uart_data_bits":8,"uart_stop_bits":1,"uart_parity_mode":"none"}}}}
        mark1=serial_size(); st,b,ms,mark,seg,sresp=await tb_call('uart_set_19200',p_set)
        d=b.get('data') if isinstance(b,dict) else None
        id_ok=bool(isinstance(b,dict) and b.get('id')=='rc-d-set19200' and type(b.get('id')) is str)
        fields_ok=bool(isinstance(d,dict) and d.get('effect')=='reboot' and d.get('saved') is True and d.get('applied') is False and d.get('restart_required') is True)
        set_ok=bool(st==200 and isinstance(b,dict) and b.get('ok') is True and id_ok and fields_ok and sresp)
        EV.add(event='uart_set_19200_verify',ok=set_ok,id_ok=id_ok,fields_ok=fields_ok,serial_response_found=bool(sresp))
        if not set_ok: raise RuntimeError(f'set 19200 response failed st={st} body={mask_net(b)}')
        c,att,err=await reconnect_after_reboot(c,'reboot19200',counter)
        await wait_mqtt_ready(c,35)
        seg1=serial_since(mark1); ser1=save_serial('reboot_19200_serial.log',seg1,'rc-d-set19200')
        await check_identity(c,EVCTL)
        st1=await c.v1('device.status',{},timeout=15); d1=st1.get('data') or {}; up1=d1.get('uptime_ms'); reset1=d1.get('reset_reason')
        cfg1=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20); dc1=cfg1.get('data') or {}
        ua1=dc1.get('uart') or {}; dp1=dc1.get('datapipe') or {}; mq1=dc1.get('mqtt') or {}; net1=dc1.get('network') or {}; rt1=await get_uart_runtime(c)
        frame1,reason1=uart_matches_saved_active(ua1,rt1.get('active'),19200,8,'none',1,'8N1'); rt1_ok=bool(rt1.get('runtime_available') and rt1.get('driver_installed') and rt1.get('active') and frame1 and rt1.get('last_apply_error')=='')
        cfg1_ok=bool(ua1.get('uart_baudrate')==19200 and ua1.get('uart_data_bits')==8 and ua1.get('uart_stop_bits')==1 and ua1.get('uart_parity_mode')=='none' and ua1.get('uart_rx_gpio')==18 and ua1.get('uart_tx_gpio')==17)
        routes1_ok=bool(dp1.get('saved')==ROUTE_WANT and dp1.get('effective')==ROUTE_WANT and dp1.get('loopback') is False)
        reboot1_ok=bool(up1 is not None and up_before is not None and up1<up_before and ser1['reply_before_reboot'] and ser1['boot_first_idx'] is not None)
        q_read1={"method":"config.get","params":{"id":"rc-d-read19200","version":"1.0","cmd":"config.get","args":{"domains":["uart","datapipe"]}}}
        st,b,ms,mark,seg,sresp=await tb_call('tb_readback_19200',q_read1)
        br_uart=((b or {}).get('data') or {}).get('uart') if isinstance(b,dict) else None; br_dp=((b or {}).get('data') or {}).get('datapipe') if isinstance(b,dict) else None
        tb_read1_ok=bool(st==200 and isinstance(b,dict) and b.get('id')=='rc-d-read19200' and b.get('ok') is True and br_uart==ua1 and br_dp==dp1 and sresp)
        rec1={'event':'reboot_19200','reconnect_attempts':att,'uptime_before':up_before,'uptime_after':up1,'rebooted':bool(up1 is not None and up_before is not None and up1<up_before),'reset_before':reset_before,'reset_after':reset1,'identity_ok':True,'cfg_ok':cfg1_ok,'uart_frame_ok':frame1,'uart_frame_reason':reason1,'rt_ok':rt1_ok,'routes_ok':routes1_ok,'tb_readback_ok':tb_read1_ok,'reply_before_reboot':ser1['reply_before_reboot'],'boot_markers':ser1['boot_markers'],'serial_segment':ser1,'uart':ua1,'uart_runtime':{k:rt1.get(k) for k in ('runtime_available','baudrate','active','driver_installed','last_apply_error')},'datapipe':dp1,'mqtt_connected':(d1.get('mqtt') or {}).get('connected'),'ok':bool(reboot1_ok and cfg1_ok and rt1_ok and routes1_ok and tb_read1_ok)}
        EV.add(**rec1); print('REBOOT19200',rec1['ok'],'up',up_before,'->',up1,'frame',frame1,reason1,'reply_before',ser1['reply_before_reboot'],'tb_read',tb_read1_ok,flush=True)
        if not rec1['ok']: raise RuntimeError('post-reboot 19200 validation failed')
        # restore 115200 via TB wrapper
        st_pre_r=await c.v1('device.status',{},timeout=15); up_pre_restore=(st_pre_r.get('data') or {}).get('uptime_ms'); reset_pre_restore=(st_pre_r.get('data') or {}).get('reset_reason')
        p_restore={"method":"config.set","params":{"id":"rc-d-restore115200","version":"1.0","cmd":"config.set","args":{"patch":{"uart_baudrate":115200,"uart_data_bits":8,"uart_stop_bits":1,"uart_parity_mode":"none"}}}}
        mark2=serial_size(); st,b,ms,mark,seg,sresp=await tb_call('restore_115200',p_restore)
        dr=b.get('data') if isinstance(b,dict) else None
        restore_set_ok=bool(st==200 and isinstance(b,dict) and b.get('id')=='rc-d-restore115200' and b.get('ok') is True and isinstance(dr,dict) and dr.get('effect')=='reboot' and dr.get('saved') is True and dr.get('applied') is False and dr.get('restart_required') is True and sresp)
        EV.add(event='restore_115200_verify',ok=restore_set_ok,id_ok=bool(isinstance(b,dict) and b.get('id')=='rc-d-restore115200'),fields_ok=bool(isinstance(dr,dict) and dr.get('effect')=='reboot' and dr.get('saved') is True and dr.get('applied') is False and dr.get('restart_required') is True),serial_response_found=bool(sresp))
        if not restore_set_ok: raise RuntimeError(f'restore 115200 response failed {mask_net(b)}')
        c,att2,err2=await reconnect_after_reboot(c,'reboot115200',counter)
        await wait_mqtt_ready(c,35)
        seg2=serial_since(mark2); ser2=save_serial('reboot_115200_serial.log',seg2,'rc-d-restore115200')
        await check_identity(c,EVCTL)
        st2=await c.v1('device.status',{},timeout=15); d2=st2.get('data') or {}; up2=d2.get('uptime_ms'); reset2=d2.get('reset_reason')
        cfg2=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20); dc2=cfg2.get('data') or {}
        ua2=dc2.get('uart') or {}; dp2=dc2.get('datapipe') or {}; mq2=dc2.get('mqtt') or {}; net2=dc2.get('network') or {}; rt2=await get_uart_runtime(c)
        frame2,reason2=uart_matches_saved_active(ua2,rt2.get('active'),115200,8,'none',1,'8N1'); rt2_ok=bool(rt2.get('runtime_available') and rt2.get('driver_installed') and rt2.get('active') and frame2 and rt2.get('last_apply_error')=='')
        cfg2_ok=bool(ua2==ua0 and dp2.get('saved')==ROUTE_WANT and dp2.get('effective')==ROUTE_WANT and dp2.get('loopback') is False)
        mq2_ok=bool(all(mq2.get(k)==bmq.get(k) for k in ('mqtt_backend','mqtt_host','mqtt_port','mqtt_use_tls','mqtt_token_set')) and (d2.get('mqtt') or {}).get('connected') is True)
        net2_ok=bool(all(net2.get(k)==bnet.get(k) for k in NET_KEYS))
        stg2,attrs2=tb_request('GET',f'/api/plugins/telemetry/DEVICE/{uuid}/values/attributes/SHARED_SCOPE'); attrs2_ok=bool(stg2==200 and attrs2==[])
        reboot2_ok=bool(up2 is not None and up_pre_restore is not None and up2<up_pre_restore and ser2['reply_before_reboot'] and ser2['boot_first_idx'] is not None)
        q_read2={"method":"config.get","params":{"id":"rc-d-read115200","version":"1.0","cmd":"config.get","args":{"domains":["uart","datapipe"]}}}
        st,b,ms,mark,seg,sresp=await tb_call('tb_readback_115200',q_read2)
        br2_uart=((b or {}).get('data') or {}).get('uart') if isinstance(b,dict) else None; br2_dp=((b or {}).get('data') or {}).get('datapipe') if isinstance(b,dict) else None
        tb_read2_ok=bool(st==200 and isinstance(b,dict) and b.get('id')=='rc-d-read115200' and b.get('ok') is True and br2_uart==ua2 and br2_dp==dp2 and sresp)
        rec2={'event':'reboot_115200','reconnect_attempts':att2,'uptime_before':up_pre_restore,'uptime_after':up2,'rebooted':bool(up2 is not None and up_pre_restore is not None and up2<up_pre_restore),'reset_before':reset_pre_restore,'reset_after':reset2,'cfg_ok':cfg2_ok,'uart_frame_ok':frame2,'uart_frame_reason':reason2,'rt_ok':rt2_ok,'mqtt_ok':mq2_ok,'network_ok':net2_ok,'shared_attrs_empty':attrs2_ok,'tb_readback_ok':tb_read2_ok,'reply_before_reboot':ser2['reply_before_reboot'],'boot_markers':ser2['boot_markers'],'serial_segment':ser2,'uart':ua2,'uart_runtime':{k:rt2.get(k) for k in ('runtime_available','baudrate','active','driver_installed','last_apply_error')},'datapipe':dp2,'ok':bool(reboot2_ok and cfg2_ok and rt2_ok and mq2_ok and net2_ok and attrs2_ok and tb_read2_ok)}
        EV.add(**rec2); print('REBOOT115200',rec2['ok'],'up',up_pre_restore,'->',up2,'frame',frame2,reason2,'reply_before',ser2['reply_before_reboot'],'tb_read',tb_read2_ok,'mqtt/net',mq2_ok,net2_ok,flush=True)
        if not rec2['ok']: raise RuntimeError('post-restore 115200 validation failed')
        overall=bool(cfg_q_ok and rt_q_ok and info_q_ok and rec1['ok'] and rec2['ok'])
        EVCTL.add(event='summary',phase='D_TB_route_uart_rc',overall_ok=overall,tb_route_query_ok=cfg_q_ok,tb_uart_runtime_ok=rt_q_ok,tb_device_info_ok=info_q_ok,reboot_19200_ok=rec1['ok'],reboot_115200_ok=rec2['ok'],final_baseline_ok=cfg2_ok and mq2_ok and net2_ok and attrs2_ok,failed=failed is not None)
        print('SUMMARY',json.dumps({'overall_ok':overall,'tb_queries':{'cfg':cfg_q_ok,'rt':rt_q_ok,'info':info_q_ok},'reboot19200':rec1['ok'],'reboot115200':rec2['ok'],'final':cfg2_ok and mq2_ok and net2_ok and attrs2_ok},ensure_ascii=False),flush=True)
        return overall
    except Exception as e:
        failed={'event':'exception','error':f'{type(e).__name__}: {e}','traceback':traceback.format_exc()}; EVCTL.add(**failed); print('EXCEPTION',failed['error'],flush=True); traceback.print_exc(); return False
    finally:
        await cleanup('script_end')
        if c is not None:
            try: await c.close()
            except Exception: pass
ok=asyncio.run(main()); sys.exit(0 if ok else 2)
