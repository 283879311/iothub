import asyncio, json, os, sys, time, re
from pathlib import Path
sys.path.insert(0, '/tmp/dp07-r6/tools/dp05_acceptance')
from r2lib import *
from bleak import BleakClient
EV=Evidence('/tmp/dp07-r6/evidence/A06_uart_remote_config.jsonl', reset=True)
SER='/tmp/dp07-r6/evidence/serial_dp07.log'
EXPECT_SHA='7c370682c'; EXPECT_DEV='IotHub-C8E4'
BASE=json.loads(Path('/tmp/dp07-r6/state/baseline.json').read_text())

def mask_net(o):
    if isinstance(o,dict):
        out={}
        for k,v in o.items():
            lk=str(k).lower()
            if lk in ('sta_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','mqtt_host','sta_password'):
                out[k]='<redacted>' if isinstance(v,str) and v else v
            elif any(x in lk for x in ('token','password','passwd','secret')) and isinstance(v,(str,int)) and not isinstance(v,bool) and v:
                out[k]='<redacted>'
            else: out[k]=mask_net(v)
        return out
    if isinstance(o,list): return [mask_net(x) for x in o]
    return o

def serial_mark():
    try: return os.path.getsize(SER)
    except Exception: return 0
def serial_segment(mark):
    try: return open(SER,'rb').read()[mark:].decode('utf-8','replace')
    except Exception: return ''
def tb_twoway(payload, timeout=20):
    uuid=env('IOTHUB_TB_DEVICE_UUID', required=True)
    t0=time.time()
    st,b=http_json('POST', tb_base()+f'/api/rpc/twoway/{uuid}', body=payload,
                   headers={**tb_headers(),'Content-Type':'application/json'}, timeout=timeout)
    return st,b,round((time.time()-t0)*1000,1)
def find_tb_serial(mark, want_id, wait=0.5):
    time.sleep(wait)
    seg=serial_segment(mark)
    pat=f'"id":{json.dumps(want_id,ensure_ascii=False,separators=(",",":"))}'
    found=None
    for line in seg.splitlines():
        m=re.search(r'rpc resp -> (\S+): (\{.*)$', line)
        if m and m.group(1).startswith('v1/devices/me/rpc/response/') and pat in m.group(2):
            found={'topic':m.group(1),'suffix':m.group(1).rsplit('/',1)[-1],'raw':m.group(2)}
    return found

async def reconnect_after_reboot(old_c, max_wait=45.0):
    t0=time.time(); down_wait=0.0
    while down_wait < 8.0 and old_c.cli.is_connected:
        await asyncio.sleep(0.1); down_wait=time.time()-t0
    if old_c.cli.is_connected:
        raise RuntimeError('old BLE connection did not drop within 8s after config.set')
    try: await old_c.close()
    except Exception: pass
    deadline=time.time()+max_wait; attempts=0; last=None
    while time.time()<deadline:
        attempts+=1
        try:
            cli=BleakClient(env_addr(), timeout=5)
            await cli.connect()
            c=BleClient(cli, env_addr() or cli.address)
            await cli.start_notify(CMD_TX, c._on_cmd)
            await cli.start_notify(DATA_TX, c._on_data)
            await asyncio.sleep(0.15)
            await c.login()
            return c, attempts, None
        except Exception as e:
            last=f'{type(e).__name__}: {e}'
            await asyncio.sleep(0.4)
    raise RuntimeError(f'BLE reconnect failed after reboot ({attempts} attempts): {last}')

async def wait_mqtt_ready(c, timeout=30.0):
    t0=time.time(); last=None
    while time.time()-t0<timeout:
        st=await c.v1('device.status',{},timeout=10)
        m=(st.get('data') or {}).get('mqtt') or {}
        last=st
        if m.get('connected') is True and (st.get('data') or {}).get('network',{}).get('sta_has_ip') is True:
            return st
        await asyncio.sleep(0.5)
    raise TimeoutError(f'MQTT not ready after reboot: {mask(last)}')

async def byte_bidir(c, uart, tag):
    out={}
    p=make_payload(128,f'DP07|{tag}|U2B|',seed=f'dp07-{tag}-u2b')
    c.clear_data(); await asyncio.to_thread(uart.flush_input)
    await asyncio.to_thread(uart.write,p)
    got=await c.wait_data(len(p),timeout=4.0,settle=0.15)
    await asyncio.sleep(0.15); got += c.take_data()
    extra_u=await asyncio.to_thread(uart.read_for,0.15)
    out['u2b']={'ok':bool(got==p and len(extra_u)==0),'sent_len':len(p),'got_len':len(got),
                'sent_sha256':sha256(p),'got_sha256':sha256(got),'extra_uart':len(extra_u),
                'first_diff':next((i for i,(a,b) in enumerate(zip(p,got)) if a!=b), None if len(p)==len(got) else min(len(p),len(got)))}
    p2=make_payload(128,f'DP07|{tag}|B2U|',seed=f'dp07-{tag}-b2u')
    await asyncio.to_thread(uart.flush_input); c.clear_data()
    await c.data_write(p2,chunk=64,response=True)
    got2=await asyncio.to_thread(uart.read_exact,len(p2),4.0,0.05)
    await asyncio.sleep(0.15); extra_u2=await asyncio.to_thread(uart.read_for,0.15)
    await asyncio.sleep(0.1); extra_b2=c.take_data()
    out['b2u']={'ok':bool(got2==p2 and len(extra_u2)==0 and len(extra_b2)==0),'sent_len':len(p2),'got_len':len(got2),
                'sent_sha256':sha256(p2),'got_sha256':sha256(got2),'extra_uart':len(extra_u2),'extra_ble':len(extra_b2),
                'first_diff':next((i for i,(a,b) in enumerate(zip(p2,got2)) if a!=b), None if len(p2)==len(got2) else min(len(p2),len(got2)))}
    return out

def serial_reboot_markers(seg):
    out=[]
    for i,line in enumerate(seg.splitlines()):
        if re.search(r'rst:0x|ESP-ROM:esp32|app_init: App version:|boot: Loaded app from partition', line):
            out.append(i)
    return out
def serial_rpc_resp_idxs(seg, want_id):
    pat=f'"id":{json.dumps(want_id,ensure_ascii=False,separators=(",",":"))}'
    out=[]
    for i,line in enumerate(seg.splitlines()):
        m=re.search(r'rpc resp -> (\S+): (\{.*)$', line)
        if m and m.group(1).startswith('v1/devices/me/rpc/response/') and pat in m.group(2):
            out.append({'idx':i,'topic':m.group(1),'suffix':m.group(1).rsplit('/',1)[-1],'raw':m.group(2)})
    return out

async def main():
    c=await open_session()
    info=await c.v1('device.info',{},timeout=10)
    if not (info.get('ok') and (info.get('data') or {}).get('build_sha')==EXPECT_SHA and (info.get('data') or {}).get('device_id')==EXPECT_DEV):
        await c.close(); raise RuntimeError(f'identity mismatch: {mask(info)}')
    st0=await c.v1('device.status',{},timeout=15); d0=st0.get('data') or {}
    cfg0=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20)
    dcfg=cfg0.get('data') or {}; ua0=dcfg.get('uart') or {}; dp0=dcfg.get('datapipe') or {}; mq0=dcfg.get('mqtt') or {}; net0=dcfg.get('network') or {}
    rt0=await get_uart_runtime(c)
    up0=d0.get('uptime_ms'); reset0=d0.get('reset_reason')
    EV.add(event='pre_state',device_info=mask(info),uptime_ms=up0,reset_reason=reset0,
           uart=ua0,uart_runtime=mask(rt0),datapipe=dp0,mqtt=mask_net(mq0),
           network_selected={k:net0.get(k) for k in ('net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2')})
    print('pre', 'uptime',up0,'reset',reset0,'uart',ua0['uart_baudrate'],ua0['uart_data_bits'],ua0['uart_parity_mode'],ua0['uart_stop_bits'],'routes',dp0.get('saved'))
    assert ua0.get('uart_baudrate')==115200 and ua0.get('uart_data_bits')==8 and ua0.get('uart_stop_bits')==1 and ua0.get('uart_parity_mode')=='none'
    assert dp0.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}

    # 1) TB wrapper config.set to 19200 8N1
    payload={"method":"config.set","params":{"id":"dp07-3","version":"1.0","cmd":"config.set","args":{"patch":{"uart_baudrate":19200,"uart_data_bits":8,"uart_stop_bits":1,"uart_parity_mode":"none"}}}}
    time.sleep(0.3); mark=serial_mark()
    st,b,ms=tb_twoway(payload,timeout=20)
    d=b.get('data') if isinstance(b,dict) else None
    id_ok=bool(isinstance(b,dict) and b.get('id')=='dp07-3' and type(b.get('id')) is str)
    fields_ok=bool(isinstance(d,dict) and d.get('effect')=='reboot' and d.get('saved') is True and d.get('applied') is False and d.get('restart_required') is True)
    sresp=find_tb_serial(mark,'dp07-3',wait=0.1)
    EV.add(event='uart_set_19200',request=mask(payload),http_status=st,elapsed_ms=ms,response=mask_net(b),
           id_ok=id_ok,fields_ok=fields_ok,serial_response=sresp,http_ok=bool(st==200 and isinstance(b,dict) and b.get('ok') is True))
    print('set19200 http',st,'fields_ok',fields_ok,json.dumps(mask(b),ensure_ascii=False)[:320],'ms',ms)
    if not (st==200 and isinstance(b,dict) and b.get('ok') is True and id_ok and fields_ok and sresp):
        await c.close(); raise RuntimeError('19200 config.set response validation failed')

    # 2) wait reboot + BLE reconnect
    c,attempts,last_err=await reconnect_after_reboot(c)
    st_ready=await wait_mqtt_ready(c,timeout=35)
    seg=serial_segment(mark)
    rpc_idxs=serial_rpc_resp_idxs(seg,'dp07-3'); boot_idxs=serial_reboot_markers(seg)
    reply_before_reboot=bool(rpc_idxs and boot_idxs and rpc_idxs[0]['idx'] < boot_idxs[0])
    # The segment contains response line before boot markers? Note serial logger starts before request; parse order.
    st1=await c.v1('device.status',{},timeout=15); d1=st1.get('data') or {}
    up1=d1.get('uptime_ms'); reset1=d1.get('reset_reason')
    info1=await c.v1('device.info',{},timeout=10)
    cfg1=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20)
    dc1=cfg1.get('data') or {}; ua1=dc1.get('uart') or {}; dp1=dc1.get('datapipe') or {}; mq1=dc1.get('mqtt') or {}; net1=dc1.get('network') or {}
    rt1=await get_uart_runtime(c)
    frame_ok,frame_reason=uart_matches_saved_active(ua1, rt1.get('active'),19200,8,'none',1,'8N1')
    rt_ok=bool(rt1.get('runtime_available') and rt1.get('driver_installed') and rt1.get('active') and frame_ok and rt1.get('last_apply_error')=='')
    cfg_ok=bool(ua1.get('uart_baudrate')==19200 and ua1.get('uart_data_bits')==8 and ua1.get('uart_stop_bits')==1 and ua1.get('uart_parity_mode')=='none' and ua1.get('uart_rx_gpio')==18 and ua1.get('uart_tx_gpio')==17)
    rebooted=bool(up1 is not None and up0 is not None and up1<up0)
    EV.add(event='post_reboot_19200',reconnect_attempts=attempts,uptime_before=up0,uptime_after=up1,reset_before=reset0,reset_after=reset1,
           rebooted=rebooted,reply_before_reboot=reply_before_reboot,serial_rpc=rpc_idxs,serial_boot_marker_first=boot_idxs[0] if boot_idxs else None,
           device_info=mask(info1),uart=ua1,uart_runtime=mask(rt1),uart_frame_match=frame_ok,uart_frame_reason=frame_reason,rt_ok=rt_ok,cfg_ok=cfg_ok,
           datapipe=dp1,mqtt=mask_net(mq1),network_selected={k:net1.get(k) for k in ('net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2')},
           mqtt_connected=(d1.get('mqtt') or {}).get('connected'))
    print('after reboot','up',up0,'->',up1,'reset',reset0,'->',reset1,'reconn attempts',attempts,'reply_before_boot',reply_before_reboot,'cfg_ok',cfg_ok,'rt_ok',rt_ok,frame_reason,'mqtt',(d1.get('mqtt') or {}).get('connected'))
    if not (rebooted and info1.get('ok') and (info1.get('data') or {}).get('build_sha')==EXPECT_SHA and cfg_ok and rt_ok and reply_before_reboot):
        await c.close(); raise RuntimeError('post-reboot 19200 validation failed')

    # TB wrapper readback after reboot
    time.sleep(0.3); markr=serial_mark()
    q={"method":"config.get","params":{"id":"dp07-19200-read","version":"1.0","cmd":"config.get","args":{"domains":["uart","datapipe"]}}}
    stq,bq,msq=tb_twoway(q); srq=find_tb_serial(markr,'dp07-19200-read',0.5)
    bq_uart=((bq or {}).get('data') or {}).get('uart') if isinstance(bq,dict) else None
    tb_read_ok=bool(stq==200 and isinstance(bq,dict) and bq.get('ok') is True and bq.get('id')=='dp07-19200-read' and bq_uart==ua1 and srq)
    EV.add(event='post_reboot_tb_readback',http_status=stq,response=mask_net(bq),serial_response=srq,tb_read_ok=tb_read_ok)
    print('TB readback after reboot',tb_read_ok,'suffix',srq.get('suffix') if srq else None)
    if not tb_read_ok:
        await c.close(); raise RuntimeError('TB wrapper readback after reboot failed')

    # 3) byte compare at 19200 8N1 (original route)
    uart=Uart(env_uart_port()); uart.configure(19200,8,'none',1)
    try:
        res=await byte_bidir(c,uart,'19200')
    finally:
        uart.close()
    EV.add(event='uart_bytes_19200',**res,ok=bool(res['u2b']['ok'] and res['b2u']['ok']))
    print('bytes19200',res)
    if not (res['u2b']['ok'] and res['b2u']['ok']):
        await c.close(); raise RuntimeError('19200 byte compare failed')

    # 4) repeat identical config -> effect=none, no reboot
    time.sleep(0.3); markd=serial_mark()
    payload_d={"method":"config.set","params":{"id":"dp07-dup","version":"1.0","cmd":"config.set","args":{"patch":{"uart_baudrate":19200,"uart_data_bits":8,"uart_stop_bits":1,"uart_parity_mode":"none"}}}}
    std,bd,msd=tb_twoway(payload_d,timeout=20)
    dd=bd.get('data') if isinstance(bd,dict) else None
    srd=find_tb_serial(markd,'dp07-dup',0.5)
    dup_ok=bool(std==200 and isinstance(bd,dict) and bd.get('ok') is True and bd.get('id')=='dp07-dup' and isinstance(dd,dict)
                and dd.get('effect')=='none' and dd.get('saved') is True and dd.get('restart_required') is False and srd)
    up_before=(await c.v1('device.status',{},timeout=15)).get('data',{}).get('uptime_ms')
    await asyncio.sleep(3.0)
    st_after=await c.v1('device.status',{},timeout=15); up_after=(st_after.get('data') or {}).get('uptime_ms')
    segd=serial_segment(markd)
    boot_markers_d=serial_reboot_markers(segd)
    # ignore any existing boot markers? Segment starts at mark before config.set, so none expected
    no_reboot_dup=bool(c.cli.is_connected and up_before is not None and up_after is not None and up_after>up_before and not boot_markers_d)
    EV.add(event='duplicate_19200',request=mask(payload_d),http_status=std,response=mask_net(bd),serial_response=srd,
           dup_ok=dup_ok,uptime_before=up_before,uptime_after=up_after,serial_boot_markers=len(boot_markers_d),no_reboot=no_reboot_dup)
    print('dup',dup_ok,'no_reboot',no_reboot_dup,'up',up_before,'->',up_after,'boot_markers',len(boot_markers_d))
    if not (dup_ok and no_reboot_dup):
        await c.close(); raise RuntimeError('duplicate 19200 check failed')

    # 5) restore original 115200 8N1 via TB wrapper
    payload_r={"method":"config.set","params":{"id":"dp07-restore-115200","version":"1.0","cmd":"config.set","args":{"patch":{"uart_baudrate":115200,"uart_data_bits":8,"uart_stop_bits":1,"uart_parity_mode":"none"}}}}
    st_pre_r=await c.v1('device.status',{},timeout=15)
    up_pre_restore=(st_pre_r.get('data') or {}).get('uptime_ms')
    time.sleep(0.3); mark_r=serial_mark()
    str_,br,msr=tb_twoway(payload_r,timeout=20)
    dr=br.get('data') if isinstance(br,dict) else None
    srr=find_tb_serial(mark_r,'dp07-restore-115200',wait=0.1)
    restore_set_ok=bool(str_==200 and isinstance(br,dict) and br.get('ok') is True and br.get('id')=='dp07-restore-115200' and isinstance(dr,dict)
                        and dr.get('effect')=='reboot' and dr.get('saved') is True and dr.get('applied') is False and dr.get('restart_required') is True and srr)
    EV.add(event='restore_uart_set',request=mask(payload_r),http_status=str_,elapsed_ms=msr,response=mask_net(br),serial_response=srr,restore_set_ok=restore_set_ok)
    print('restore set',restore_set_ok,json.dumps(mask(br),ensure_ascii=False)[:320])
    if not restore_set_ok:
        await c.close(); raise RuntimeError('restore 115200 config.set failed')
    c,attempts2,_=await reconnect_after_reboot(c)
    await wait_mqtt_ready(c,timeout=35)
    segr=serial_segment(mark_r); rpcr=serial_rpc_resp_idxs(segr,'dp07-restore-115200'); bootr=serial_reboot_markers(segr)
    restore_reply_before=bool(rpcr and bootr and rpcr[0]['idx']<bootr[0])
    st2=await c.v1('device.status',{},timeout=15); d2=st2.get('data') or {}
    info2=await c.v1('device.info',{},timeout=10)
    cfg2=await c.v1('config.get',{'domains':['uart','datapipe','mqtt','network']},timeout=20)
    dc2=cfg2.get('data') or {}; ua2=dc2.get('uart') or {}; dp2=dc2.get('datapipe') or {}; mq2=dc2.get('mqtt') or {}; net2=dc2.get('network') or {}
    rt2=await get_uart_runtime(c)
    frame_ok2,frame_reason2=uart_matches_saved_active(ua2, rt2.get('active'),115200,8,'none',1,'8N1')
    rt_ok2=bool(rt2.get('runtime_available') and rt2.get('driver_installed') and rt2.get('active') and frame_ok2 and rt2.get('last_apply_error')=='')
    uart_orig=ua0
    cfg_restored=bool(ua2==uart_orig)
    routes_restored=bool(dp2.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2} and dp2.get('effective')==dp2.get('saved') and dp2.get('loopback') is False)
    # compare mqtt/network selected against baseline raw (no sensitive output)
    mq_match=bool((mq2.get('mqtt_backend')==mq0.get('mqtt_backend') and mq2.get('mqtt_port')==mq0.get('mqtt_port') and mq2.get('mqtt_use_tls')==mq0.get('mqtt_use_tls') and mq2.get('mqtt_token_set')==mq0.get('mqtt_token_set')))
    net_keys=['net_mode','sta_use_static','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2']
    net_match=bool(all(net2.get(k)==net0.get(k) for k in net_keys))
    up2=d2.get('uptime_ms'); reset2=d2.get('reset_reason')
    rebooted2=bool(up2 is not None and up_pre_restore is not None and up2<up_pre_restore)
    EV.add(event='post_restore_115200',reconnect_attempts=attempts2,uptime_before=up_pre_restore,uptime_after=up2,reset_after=reset2,
           rebooted=rebooted2,reply_before_reboot=restore_reply_before,serial_rpc=rpcr,serial_boot_marker_first=bootr[0] if bootr else None,
           device_info=mask(info2),uart=ua2,uart_runtime=mask(rt2),uart_frame_match=frame_ok2,uart_frame_reason=frame_reason2,rt_ok=rt_ok2,
           uart_matches_pre=cfg_restored,datapipe=dp2,routes_restored=routes_restored,mqtt_match=mq_match,network_match=net_match,
           mqtt=mask_net(mq2),network_selected={k:net2.get(k) for k in ('net_mode','sta_use_static')},mqtt_connected=(d2.get('mqtt') or {}).get('connected'))
    print('post restore','up',up_pre_restore,'->',up2,'reset',reset2,'cfg_match',cfg_restored,'rt_ok',rt_ok2,frame_reason2,'routes',routes_restored,'mqtt/network match',mq_match,net_match)
    if not (rebooted2 and info2.get('ok') and (info2.get('data') or {}).get('build_sha')==EXPECT_SHA and cfg_restored and rt_ok2 and routes_restored and mq_match and net_match and restore_reply_before):
        await c.close(); raise RuntimeError('post-restore 115200 validation failed')

    # TB readback + byte compare at restored 115200
    time.sleep(0.3); markr2=serial_mark()
    q2={"method":"config.get","params":{"id":"dp07-restored-read","version":"1.0","cmd":"config.get","args":{"domains":["uart","datapipe"]}}}
    stq2,bq2,_=tb_twoway(q2); srq2=find_tb_serial(markr2,'dp07-restored-read',0.5)
    bq2_uart=((bq2 or {}).get('data') or {}).get('uart') if isinstance(bq2,dict) else None
    tb_read_ok2=bool(stq2==200 and isinstance(bq2,dict) and bq2.get('ok') is True and bq2.get('id')=='dp07-restored-read' and bq2_uart==ua2 and srq2)
    EV.add(event='restored_tb_readback',http_status=stq2,response=mask_net(bq2),serial_response=srq2,tb_read_ok=tb_read_ok2)
    print('TB readback restored',tb_read_ok2)
    if not tb_read_ok2:
        await c.close(); raise RuntimeError('restored TB readback failed')
    uart=Uart(env_uart_port()); uart.configure(115200,8,'none',1)
    try:
        res2=await byte_bidir(c,uart,'115200restored')
    finally:
        uart.close()
    EV.add(event='uart_bytes_restored_115200',**res2,ok=bool(res2['u2b']['ok'] and res2['b2u']['ok']))
    print('bytes restored',res2)
    if not (res2['u2b']['ok'] and res2['b2u']['ok']):
        await c.close(); raise RuntimeError('restored 115200 byte compare failed')

    # final summary and no config drift
    st3=await c.v1('device.status',{},timeout=15)
    EV.add(event='uart_summary',overall_ok=True,uart_restored=cfg_restored,uart_runtime_ok=rt_ok2,
           routes_restored=routes_restored,mqtt_match=mq_match,network_match=net_match,
           uptime_ms=(st3.get('data') or {}).get('uptime_ms'),reset_reason=(st3.get('data') or {}).get('reset_reason'),
           mqtt_connected=((st3.get('data') or {}).get('mqtt') or {}).get('connected'),connected=c.cli.is_connected)
    print('SUMMARY uart restored',cfg_restored,'runtime',rt_ok2,'routes',routes_restored,'connected',c.cli.is_connected)
    await c.close()

asyncio.run(main())
