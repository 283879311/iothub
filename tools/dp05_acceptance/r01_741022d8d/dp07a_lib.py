import asyncio, json, os, sys, time, re
from pathlib import Path
sys.path.insert(0, '/tmp/dp07-r01-device-20261221/tools/dp05_acceptance')
from r2lib import *
import serial

EXPECT_SHA='741022d8d'; EXPECT_VER='1.3-24485527-dirty'; EXPECT_DEV='IotHub-C8E4'
SER='/tmp/dp07-r01-device-20261221/evidence/serial_r01.log'
CMD_RX='6e400004-b5a3-f393-e0a9-e50e24dcca9e'

def mask_net(o):
    if isinstance(o,dict):
        out={}
        for k,v in o.items():
            lk=str(k).lower()
            if lk in ('sta_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','mqtt_host','sta_password','bssid','connected_ssid','client_id','mac','password','token','mqtt_token'):
                out[k]='<redacted>' if isinstance(v,str) and v else v
            elif any(x in lk for x in ('token','password','passwd','secret')) and isinstance(v,(str,int)) and not isinstance(v,bool) and v:
                out[k]='<redacted>'
            else: out[k]=mask_net(v)
        return out
    if isinstance(o,list): return [mask_net(x) for x in o]
    return o

def serial_size():
    try: return os.path.getsize(SER)
    except Exception: return 0
def serial_since(size):
    try:
        with open(SER,'rb') as f:
            f.seek(size); return f.read().decode('utf-8','ignore').replace('\r','')
    except Exception: return ''
async def wait_serial_after(size, substr, timeout=3.0):
    t0=time.monotonic(); dl=t0+timeout
    while time.monotonic()<dl:
        txt=serial_since(size)
        if substr in txt: return txt, True, round(time.monotonic()-t0,3)
        await asyncio.sleep(0.01)
    return serial_since(size), False, round(time.monotonic()-t0,3)
def parse_pipe_snapshots(text):
    out={}
    for m in re.finditer(r'I \((\d+)\) diag: pipe\[(\d)\] rx=(\d+) peak=(\d+) overrun=(\d+) tx=(\d+) drop=(\d+) busy_timeout=(\d+)', text):
        out[int(m.group(2))]={'dev_ms':int(m.group(1)),'rx':int(m.group(3)),'peak':int(m.group(4)),'overrun':int(m.group(5)),
                              'tx':int(m.group(6)),'drop':int(m.group(7)),'busy_timeout':int(m.group(8))}
    return out
def latest_pipe_snapshots():
    return parse_pipe_snapshots(serial_since(0))
async def wait_pipe_after(uptime_ms, timeout=45.0):
    dl=time.monotonic()+timeout
    while time.monotonic()<dl:
        snaps=latest_pipe_snapshots()
        if all(p in snaps for p in (0,1,2)) and min(snaps[p]['dev_ms'] for p in (0,1,2))>uptime_ms:
            return snaps
        await asyncio.sleep(0.5)
    return None

async def wait_fresh_pipe(ref_dev_ms, timeout=40.0):
    dl=time.monotonic()+timeout
    while time.monotonic()<dl:
        snaps=latest_pipe_snapshots()
        if all(p in snaps for p in (0,1,2)) and min(snaps[p]['dev_ms'] for p in (0,1,2))>ref_dev_ms:
            return snaps
        await asyncio.sleep(0.5)
    return None
def pipe_delta(before,after):
    if not after: return None
    d={}
    for p in (0,1,2):
        if p in before and p in after:
            d[str(p)]={k:after[p][k]-before[p][k] for k in ('rx','peak','overrun','tx','drop','busy_timeout')}
            d[str(p)]['raw']=after[p]
    return d

async def wait_mqtt_state(c, backend, port, timeout=25):
    t0=time.time(); last=None
    while time.time()-t0<timeout:
        st=await c.v1('device.status',{},timeout=10)
        cf=await c.v1('config.get',{'domains':['mqtt']},timeout=10)
        mq=(cf.get('data') or {}).get('mqtt') or {}
        md=(st.get('data') or {}).get('mqtt') or {}
        last=(mq,md,st)
        if mq.get('mqtt_backend')==backend and mq.get('mqtt_port')==port and md.get('connected') is True:
            return True,mq,md,st
        await asyncio.sleep(0.4)
    return False,(last[0] if last else None),(last[1] if last else None),(last[2] if last else None)

async def ensure_custom(c):
    cf=await c.v1('config.get',{'domains':['mqtt']},timeout=15)
    mq=(cf.get('data') or {}).get('mqtt') or {}
    port=int(env('IOTHUB_CUSTOM_PORT','1883'))
    if mq.get('mqtt_backend')=='custom' and mq.get('mqtt_port')==port and mq.get('connected') is True:
        return {'switched':False,'mqtt':mq}
    patch={'mqtt_backend':'custom','mqtt_host':env('IOTHUB_CUSTOM_HOST',required=True),'mqtt_port':port,'mqtt_use_tls':False,'token_clear':True}
    r=await c.v1('config.set',{'patch':patch},timeout=20)
    ok,mq1,md,st=await wait_mqtt_state(c,'custom',port,timeout=25)
    rec={'switched':True,'response':mask(r),'ok':ok,'mqtt':mask_net(mq1 or {}),'status_mqtt':md}
    if not (r.get('ok') and ok): raise RuntimeError(f'custom switch failed: {mask(r)}')
    return rec

async def restore_tb(c):
    patch={'mqtt_backend':'tb_selfhost','mqtt_host':env('IOTHUB_TB_HOST',required=True),'mqtt_port':int(env('IOTHUB_TB_PORT','21883')),
           'mqtt_use_tls':False,'mqtt_token':env('IOTHUB_TB_TOKEN',required=True)}
    r=await c.v1('config.set',{'patch':patch},timeout=20)
    ok,mq1,md,st=await wait_mqtt_state(c,'tb_selfhost',int(env('IOTHUB_TB_PORT','21883')),timeout=30)
    rec={'response':mask(r),'ok':ok,'mqtt':mask_net(mq1 or {}),'status_mqtt':md}
    if not (r.get('ok') and ok): raise RuntimeError(f'TB restore failed: {mask(r)}')
    return rec

async def fast_config_set(c, patch, timeout=5.0):
    c.seq += 1; rid=f'fast-{int(time.time()*1000)}-{c.seq}'
    req={'id':rid,'version':'1.0','cmd':'config.set','args':{'patch':patch}}
    if c.token: req['token']=c.token
    payload=(json.dumps(req,separators=(',',':'))+'\n').encode()
    for i in range(0,len(payload),200):
        await c.cli.write_gatt_char(CMD_RX,payload[i:i+200],response=True)
    deadline=time.time()+timeout
    while time.time()<deadline:
        if rid in c.pending: return c.pending.pop(rid)
        await asyncio.sleep(0.005)
    raise TimeoutError('fast config.set timeout')

async def mqtt_rpc(pc, req, timeout=5.0):
    mark=pc.mark(); t0=time.time(); pc.publish(CUSTOM_RPC,json.dumps(req,separators=(',',':')),1,timeout=5)
    dl=time.time()+timeout; resp=None; cnt=0
    while time.time()<dl:
        msgs=[m for m in pc.since(mark) if m['topic']==CUSTOM_RESP]
        for m in msgs:
            try: obj=json.loads(m['payload'].decode())
            except Exception: continue
            if str(obj.get('id'))==str(req.get('id')): resp=obj; break
        if resp is not None:
            await asyncio.sleep(0.05)
            cnt=len([m for m in pc.since(mark) if m['topic']==CUSTOM_RESP]); break
        await asyncio.sleep(0.01)
    return resp,cnt,round(time.time()-t0,3)

async def set_routes_ble(c,u,b,m,label,ev=None):
    patch={'data_route_uart1':u,'data_route_ble':b,'data_route_mqtt':m}
    r=await c.v1('config.set',{'patch':patch},timeout=20)
    dp=await get_datapipe(c)
    want={'data_route_uart1':u,'data_route_ble':b,'data_route_mqtt':m}
    ok=bool(r.get('ok') and dp.get('saved')==want and dp.get('effective')==want and dp.get('loopback') is False and dp.get('mqtt_exclusive')==bool((m&1) and not (b&1)))
    if ev is not None: ev.add(event='route_set',label=label,want=[u,b,m],response=mask(r),datapipe=dp,ok=ok)
    if not ok: raise RuntimeError(f'route set {label} failed: {mask(r)} {dp}')
    await asyncio.sleep(0.15)
    return dp

async def status_up(c):
    st=await c.v1('device.status',{},timeout=12); return (st.get('data') or {}).get('uptime_ms')
def first_diff(a,b):
    return next((i for i,(x,y) in enumerate(zip(a,b)) if x!=y), None if len(a)==len(b) else min(len(a),len(b)))
async def wait_ble(c,n,timeout=5.0,tail=0.2):
    dl=time.time()+timeout
    while time.time()<dl and len(c.data_buf)<n:
        await asyncio.sleep(0.002)
    await asyncio.sleep(tail)
    return c.take_data()
async def wait_prefix(c,n=256,timeout=2.0):
    dl=time.time()+timeout
    while time.time()<dl and len(c.data_buf)<n:
        await asyncio.sleep(0.001)
    return bytes(c.data_buf)
def notif_brief(c,lm,t0):
    out=[]; off=0
    for x in c.data_log_since(lm):
        out.append({'dt_ms':round((x['t']-t0)*1000,2),'len':x['len'],'offset':off,'sha256':sha256(x['data'])[:16]})
        off+=x['len']
    return out,off
def drain_uart(uart,duration=1.5,idle=0.25):
    end=time.time()+duration; last=time.time(); out=bytearray()
    while time.time()<end:
        b=uart.read_for(0.01)
        if b: out.extend(b); last=time.time()
        elif time.time()-last>idle: break
    return bytes(out)
def read_n_stop(uart,n,timeout=1.0):
    out=bytearray(); dl=time.time()+timeout
    while time.time()<dl and len(out)<n:
        b=uart.ser.read(min(4096,n-len(out)))
        if b: out.extend(b)
        else: time.sleep(0.002)
    return bytes(out)
async def check_identity(c,ev=None):
    info=await c.v1('device.info',{},timeout=10)
    d=info.get('data') or {}
    ok=bool(info.get('ok') and d.get('device_id')==EXPECT_DEV and d.get('build_sha')==EXPECT_SHA and d.get('firmware')==EXPECT_VER)
    if ev is not None: ev.add(event='identity',device_info=mask(info),ok=ok)
    if not ok: raise RuntimeError(f'identity mismatch: {mask(info)}')
    return info
