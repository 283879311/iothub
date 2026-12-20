import asyncio, json, os, sys, time, re
from pathlib import Path
sys.path.insert(0, '/tmp/dp07-r6/tools/dp05_acceptance')
from r2lib import *
EV=Evidence('/tmp/dp07-r6/evidence/A04_readonly_baseline.jsonl', reset=True)
SER='/tmp/dp07-r6/evidence/serial_dp07.log'
STATE=Path('/tmp/dp07-r6/state'); STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
EXPECT_SHA='7c370682c'; EXPECT_DEV='IotHub-C8E4'

def mask_net(o):
    if isinstance(o,dict):
        out={}
        for k,v in o.items():
            lk=str(k).lower()
            if lk in ('sta_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','mqtt_host','sta_password'):
                out[k]='<redacted>' if isinstance(v,str) and v else v
            elif any(x in lk for x in ('token','password','passwd','secret')) and isinstance(v,(str,int)) and not isinstance(v,bool) and v:
                out[k]='<redacted>'
            else:
                out[k]=mask_net(v)
        return out
    if isinstance(o,list): return [mask_net(x) for x in o]
    return o

def serial_mark():
    try: return os.path.getsize(SER)
    except Exception: return 0

def serial_new_responses(mark, wait=0.4):
    time.sleep(wait)
    try:
        data=open(SER,'rb').read()[mark:].decode('utf-8','replace')
    except Exception:
        return []
    out=[]
    for line in data.splitlines():
        m=re.search(r'rpc resp -> (\S+): (\{.*)$', line)
        if m:
            topic=m.group(1); body=m.group(2)
            try: obj=json.loads(body)
            except Exception: obj=None
            out.append({'topic':topic,'suffix':topic.rsplit('/',1)[-1] if topic.startswith('v1/devices/me/rpc/response/') else None,'body':obj,'raw':body})
    return out

def tb_twoway(payload, timeout=20):
    uuid=env('IOTHUB_TB_DEVICE_UUID', required=True)
    t0=time.time()
    st,b=http_json('POST', tb_base()+f'/api/rpc/twoway/{uuid}', body=payload,
                   headers={**tb_headers(),'Content-Type':'application/json'}, timeout=timeout)
    return st,b,round((time.time()-t0)*1000,1)

async def main():
    out={}
    # TB instance / device/UUID verification (read-only)
    uuid=env('IOTHUB_TB_DEVICE_UUID', required=True)
    st_dev,dev=tb_request('GET', f'/api/device/{uuid}')
    st_cred,cred=tb_request('GET', f'/api/device/{uuid}/credentials')
    cred_match=bool(isinstance(cred,dict) and cred.get('credentialsId')==env('IOTHUB_TB_TOKEN'))
    st_attrs,attrs=tb_request('GET', f'/api/plugins/telemetry/DEVICE/{uuid}/values/attributes/SHARED_SCOPE')
    tb_info={'http_device_status':st_dev,'device_id_uuid':(dev or {}).get('id',{}).get('id') if isinstance(dev,dict) else None,
             'device_name':(dev or {}).get('name') if isinstance(dev,dict) else None,
             'device_type':(dev or {}).get('type') if isinstance(dev,dict) else None,
             'credentials_status':st_cred,'credentials_match_env':cred_match,
             'shared_attrs_status':st_attrs,'shared_attrs':attrs}
    EV.add(event='tb_instance', **tb_info)
    print('TB instance', json.dumps(tb_info, ensure_ascii=False))
    if st_dev!=200 or not cred_match or st_attrs!=200:
        raise RuntimeError(f'TB precheck failed: {tb_info}')

    # BLE baseline
    c=await open_session()
    info=await c.v1('device.info',{},timeout=10)
    status=await c.v1('device.status',{},timeout=15)
    cfg_r=await c.v1('config.get',{'domains':['datapipe','uart','mqtt','network','bluetooth']},timeout=20)
    rt_r=await c.v1('uart.runtime',{},timeout=15)
    cfg=(cfg_r.get('data') or {}) if isinstance(cfg_r,dict) else {}
    dp=cfg.get('datapipe') or {}; ua=cfg.get('uart') or {}; mq=cfg.get('mqtt') or {}; net=cfg.get('network') or {}
    info_d=info.get('data') or {}
    info_ok=bool(info.get('ok') and info_d.get('device_id')==EXPECT_DEV and info_d.get('build_sha')==EXPECT_SHA)
    cfg_ok=bool(cfg_r.get('ok') and dp.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}
                and dp.get('effective')==dp.get('saved') and dp.get('loopback') is False and dp.get('mqtt_exclusive') is False
                and ua.get('uart_baudrate')==115200 and ua.get('uart_data_bits')==8 and ua.get('uart_stop_bits')==1
                and ua.get('uart_parity_mode')=='none' and ua.get('uart_rx_gpio')==18 and ua.get('uart_tx_gpio')==17)
    rt=rt_r.get('data') or {}
    frame_match,frame_reason=uart_matches_saved_active(ua, rt.get('active'),115200,8,'none',1,'8N1')
    rt_ok=bool(rt_r.get('ok') and rt.get('runtime_available') and rt.get('driver_installed') and frame_match and rt.get('last_apply_error')=='')
    uptime0=(status.get('data') or {}).get('uptime_ms')
    EV.add(event='ble_baseline', info=mask(info), info_ok=info_ok,
           status={k:(status.get('data') or {}).get(k) for k in ('uptime_ms','reset_reason','partition')},
           status_mqtt=(status.get('data') or {}).get('mqtt'),
           status_network={k:((status.get('data') or {}).get('network') or {}).get(k) for k in ('sta_connected','sta_has_ip','cfg_state','mqtt_connected','sta_ssid')},
           config=mask_net(cfg), config_ok=cfg_ok, uart_runtime=mask(rt), uart_runtime_ok=rt_ok,
           uart_match=frame_match, uart_match_reason=frame_reason)
    print('BLE info', json.dumps(mask(info), ensure_ascii=False))
    print('BLE cfg_ok', cfg_ok, 'rt_ok', rt_ok, frame_reason, 'uptime', uptime0)
    if not (info_ok and cfg_ok and rt_ok):
        await c.close(); raise RuntimeError('BLE baseline check failed')

    # Save local raw baseline for later exact restore/comparison (not for evidence bundle)
    baseline={'ts':now_iso(),'info':info,'status':status,'config':cfg,'uart_runtime':rt,'tb_instance':tb_info}
    p=STATE/'baseline.json'; p.write_text(json.dumps(baseline, ensure_ascii=False)); os.chmod(p,0o600)

    # Read-only TB twoway queries
    queries=[
      ('device.info', {"method":"device.info","params":{"id":"dp07-read-info","version":"1.0","cmd":"device.info","args":{}}}, 'device.info'),
      ('config.get', {"method":"config.get","params":{"id":"dp07-read-config","version":"1.0","cmd":"config.get","args":{"domains":["datapipe","uart"]}}}, 'config.get'),
      ('uart.runtime', {"method":"uart.runtime","params":{"id":"dp07-read-uart","version":"1.0","cmd":"uart.runtime","args":{}}}, 'uart.runtime'),
    ]
    results={}
    for name,payload,cmd in queries:
        time.sleep(0.25)
        mark=serial_mark()
        st,body,ms=tb_twoway(payload,timeout=20)
        sresp=serial_new_responses(mark, wait=0.5)
        # Find serial response matching id
        want_id=payload['params']['id']
        match_s=None
        want_pat=json.dumps(want_id, ensure_ascii=False, separators=(',',':'))
        for sr in reversed(sresp):
            raw=sr.get('raw') or ''
            if f'"id":{want_pat}' in raw:
                match_s=sr; break
        resp_ok=False
        if isinstance(body,dict):
            resp_ok=bool(body.get('id')==want_id and type(body.get('id')) is type(want_id) and body.get('ok') is True and isinstance(body.get('data'),dict))
        if cmd=='device.info' and resp_ok:
            d=body['data']; resp_ok=bool(d.get('device_id')==EXPECT_DEV and d.get('build_sha')==EXPECT_SHA)
        if cmd=='config.get' and resp_ok:
            d=body['data']; ddp=d.get('datapipe') or {}; dua=d.get('uart') or {}
            resp_ok=bool(ddp.get('saved')=={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}
                         and ddp.get('effective')==ddp.get('saved') and ddp.get('loopback') is False
                         and dua.get('uart_baudrate')==115200 and dua.get('uart_data_bits')==8 and dua.get('uart_stop_bits')==1 and dua.get('uart_parity_mode')=='none')
        if cmd=='uart.runtime' and resp_ok:
            d=body['data']; m_reason=None
            try: m_reason=uart_matches_saved_active(ua, d.get('active'),115200,8,'none',1,'8N1')[0]
            except Exception: m_reason=False
            resp_ok=bool(d.get('runtime_available') and d.get('driver_installed') and m_reason and d.get('last_apply_error')=='')
        sp_ok=bool(match_s and match_s.get('suffix') and match_s.get('raw') and
                   f'"id":{want_pat}' in match_s['raw'] and '"ok":true' in match_s['raw'])
        rec={'event':'tb_readonly_rpc','cmd':cmd,'request':mask(payload),'http_status':st,'elapsed_ms':ms,
             'response':mask_net(body) if isinstance(body,dict) else str(body)[:400],
             'id_value':body.get('id') if isinstance(body,dict) else None,
             'id_type':type(body.get('id')).__name__ if isinstance(body,dict) else None,
             'ok':resp_ok,'serial_response':{'topic':match_s.get('topic') if match_s else None,'suffix':match_s.get('suffix') if match_s else None,'body':mask_net(match_s.get('body')) if match_s and isinstance(match_s.get('body'),dict) else (match_s.get('raw')[:220] if match_s else None)},
             'serial_topic_ok':sp_ok}
        EV.add(**rec)
        print('TB readonly',cmd,'http',st,'ok',resp_ok,'serial_topic_ok',sp_ok,'suffix',rec['serial_response']['suffix'],'id',repr(rec['id_value']),rec['id_type'],'ms',ms)
        results[cmd]=bool(st==200 and resp_ok and sp_ok)
        if not results[cmd]:
            await c.close(); raise RuntimeError(f'TB readonly {cmd} failed: {rec}')
    st_final=await c.v1('device.status',{},timeout=15)
    up1=(st_final.get('data') or {}).get('uptime_ms')
    no_reboot=bool(c.cli.is_connected and uptime0 is not None and up1 is not None and up1>uptime0)
    EV.add(event='baseline_summary',results=results,uptime_before=uptime0,uptime_after=up1,no_reboot=no_reboot,
           overall_ok=bool(all(results.values()) and info_ok and cfg_ok and rt_ok and no_reboot))
    print('BASELINE SUMMARY', json.dumps(results), 'no_reboot', no_reboot, 'uptime', uptime0, '->', up1)
    await c.close()

asyncio.run(main())
