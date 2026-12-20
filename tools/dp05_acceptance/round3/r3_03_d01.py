import asyncio,sys,json,time
sys.path.insert(0,'/tmp/dp05-r3')
from r3lib import *
EV=Evidence('/tmp/dp05-r3/evidence/r3_03_d01.jsonl',reset=True)
async def m2u(c,uart,pc,p,r,timeout=4,tail=0.4):
    uart.flush_input(); c.clear_data(); mark=pc.mark(); t0=time.time()
    mid=pc.publish(DOWN_TOPIC,p,qos=1,timeout=5); tp=time.time()-t0
    got=uart.read_exact(len(p),timeout=timeout,settle=0.03)
    el=time.time()-t0
    await asyncio.sleep(tail)
    tail_b=c.take_data(); tail_u=uart.read_for(0.03)
    up=b''.join(m['payload'] for m in pc.since(mark) if m['topic']==UP_TOPIC)
    ok=(got==p and len(tail_b)==0 and len(tail_u)==0 and len(up)==0)
    rec={'dir':'MQTT->UART','round':r,'size':len(p),'ok':ok,'got_len':len(got),'sent_sha256':sha256(p),'got_sha256':sha256(got),
         'pub_s':round(tp,3),'elapsed_s':round(el,3),'tail_ble':len(tail_b),'tail_uart':len(tail_u),'extra_up':len(up),'pub_mid':mid}
    if not ok:
        rec['first_diff']=next((i for i,(a,b) in enumerate(zip(p,got)) if a!=b),min(len(p),len(got)))
    EV.add(event='round',**rec); return ok,rec
async def u2m(c,uart,pc,p,r,timeout=4,tail=0.5):
    uart.flush_input(); c.clear_data(); mark=pc.mark(); t0=time.time()
    uart.write(p)
    b,msgs=await asyncio.to_thread(pc.wait_bytes,UP_TOPIC,len(p),timeout,mark,0.15)
    el=time.time()-t0
    await asyncio.sleep(tail)
    more=[m for m in pc.since(mark) if m['topic']==UP_TOPIC]
    b_all=b''.join(m['payload'] for m in more)
    tail_b=c.take_data(); tail_u=uart.read_for(0.03)
    ok=(b_all==p and len(tail_b)==0 and len(tail_u)==0)
    metas=[{'t':round(m['t']-t0,4),'len':len(m['payload']),'mid':m.get('mid'),'dup':m.get('dup'),'qos':m.get('qos'),'retain':m.get('retain')} for m in more]
    rec={'dir':'UART->MQTT','round':r,'size':len(p),'ok':ok,'got_len':len(b_all),'sent_sha256':sha256(p),'got_sha256':sha256(b_all),
         'elapsed_s':round(el,3),'tail_ble':len(tail_b),'tail_uart':len(tail_u),'up_msg_count':len(more),'up_msgs':metas,'extra_up_bytes':len(b_all)-len(p)}
    if not ok:
        rec['first_diff']=next((i for i,(a,b) in enumerate(zip(p,b_all)) if a!=b),min(len(p),len(b_all)))
    EV.add(event='round',**rec); return ok,rec
async def main():
    c=await open_session(); await c.login()
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    pc=MqttPc(env('IOTHUB_CUSTOM_HOST'),int(env('IOTHUB_CUSTOM_PORT')),name='r3d01'); pc.connect(8)
    pc.subscribe(UP_TOPIC,1,5); pc.subscribe(CUSTOM_RESP,1,5)
    # MQTT -> UART sizes 600,1024,2048 + one arbitrary binary payload (no ASCII path)
    await set_routes(c,0,0,1,EV,'D01_M2U')
    res={}
    for size in [600,1024,2048]:
        p=make_payload(size,f'R3D01M|{size}|',seed=f'd01m{size}',seven_bit=False,include_specials=True)
        ok,rec=await m2u(c,uart,pc,p,0)
        res[f'M2U_{size}']=ok
        if not ok: print('FAIL',rec); break
    # raw bytes with all 0..255 and JSON-looking command data (must not execute RPC)
    raw=bytes(range(256))*4  # 1024 bytes incl NUL
    ok,rec=await m2u(c,uart,pc,raw,1)
    rec['kind']='binary_0..255_x4'; res['M2U_binary']=ok; EV.add(event='note',kind='binary_round_recorded')
    js=b'{"id":999,"version":"1.0","cmd":"device.info","args":{}}'
    mark=pc.mark()
    okj,recj=await m2u(c,uart,pc,js,2)
    await asyncio.sleep(0.4)
    resp=[m for m in pc.since(mark) if m['topic']==CUSTOM_RESP]
    recj['rpc_response_count_on_data_json']=len(resp); recj['ok']=bool(okj and len(resp)==0)
    res['M2U_json_as_data_not_rpc']=recj['ok']
    # actual RPC channel works
    rid=f'r3d01-{int(time.time())}'
    req=json.dumps({'id':rid,'version':'1.0','cmd':'device.info','args':{}},separators=(',',':')).encode()
    t0=time.time(); rmid=pc.publish(CUSTOM_RPC,req,qos=1,timeout=5)
    rmsg=pc.wait_for(lambda m: m['topic']==CUSTOM_RESP,3,start=mark)
    rpc_ok=False; rpc_rec={}
    if rmsg:
        try: robj=json.loads(rmsg['payload'])
        except Exception: robj=None
        rpc_ok=bool(isinstance(robj,dict) and robj.get('ok') is True and str(robj.get('id'))==rid)
        rpc_rec={'topic':rmsg['topic'],'len':len(rmsg['payload']),'ok':rpc_ok,'id_match':isinstance(robj,dict) and str(robj.get('id'))==rid,
                 'resp_cmd':robj.get('cmd') if isinstance(robj,dict) else None,'device_id_match':isinstance(robj,dict) and (robj.get('data') or {}).get('device_id')=='IotHub-C8E4'}
    else: rpc_rec={'timeout':True}
    rpc_rec['pub_mid']=rmid; rpc_rec['elapsed_s']=round(time.time()-t0,3)
    EV.add(event='custom_rpc',**rpc_rec); res['custom_rpc_device_info']=rpc_ok
    # UART -> MQTT sizes 600,1024,2048
    await set_routes(c,4,0,0,EV,'D01_U2M')
    for size in [600,1024,2048]:
        p=make_payload(size,f'R3D01U|{size}|',seed=f'd01u{size}',seven_bit=False,include_specials=True)
        ok,rec=await u2m(c,uart,pc,p,0)
        res[f'U2M_{size}']=ok
        if not ok: print('FAIL',rec); break
    # RPC still works while route UART->MQTT (data plane vs control)
    rid2=f'r3d01b-{int(time.time())}'
    req2=json.dumps({'id':rid2,'version':'1.0','cmd':'device.info','args':{}},separators=(',',':')).encode()
    mark2=pc.mark(); pc.publish(CUSTOM_RPC,req2,qos=1,timeout=5)
    rmsg2=pc.wait_for(lambda m: m['topic']==CUSTOM_RESP,3,start=mark2)
    rpc2_ok=bool(rmsg2 and json.loads(rmsg2['payload']).get('ok') is True)
    EV.add(event='custom_rpc',phase='U2M',ok=rpc2_ok); res['custom_rpc_under_data_load']=rpc2_ok
    await set_routes(c,2,5,2,EV,'D01_RESTORE_ROUTES')
    EV.add(event='summary',results=res)
    print('SUMMARY',json.dumps(res))
    uart.close(); pc.close(); await c.close()
asyncio.run(main())
