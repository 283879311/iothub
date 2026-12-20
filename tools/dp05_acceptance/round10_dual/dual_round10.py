import asyncio, sys, json, time, hashlib, base64, serial, re, os, threading
from pathlib import Path
from bleak import BleakClient
sys.path.insert(0, '/tmp/dp07c-dual-20261220')
from dp07a_lib import *

EV=Evidence('/tmp/dp07c-dual-20261220/evidence/dual_rounds.jsonl', reset=True)
EVCTL=Evidence('/tmp/dp07c-dual-20261220/evidence/dual_control.jsonl', reset=True)
RAW=Path('/tmp/dp07c-dual-20261220/evidence/raw'); RAW.mkdir(parents=True, exist_ok=True)
EXPECT=[
 (0, 'R10|A|u2b|R0|', 'r10a-u2b-0', '7679dcea93e699266158f921b364a138b4efabfa6bbb84196aea2b514401c39e'),
 (1, 'R10|A|u2b|R1|', 'r10a-u2b-1', 'cb6a74711b61c445b2ce97ed1260947da4689050636ec193c4e8e93ef4dea7a4'),
]

class DiagBleClient(BleClient):
    def __init__(self, cli, address):
        super().__init__(cli, address); self.raw_notifs=[]; self.conn_gen=0
    def _on_data(self, _c, data):
        t=time.monotonic_ns(); b=bytes(data)
        self.raw_notifs.append({'seq':len(self.raw_notifs),'mono_ns':t,'len':len(b),'data':b,'sub_gen':self.subscription_generation,'conn_gen':self.conn_gen})
        super()._on_data(_c,data)

class DiagMqttPc(MqttPc):
    def __init__(self,*a,**kw):
        super().__init__(*a,**kw)
        self.raw_msgs=[]; self.mq_lock=threading.Lock(); self.conn_gen=0
    def _on_connect(self,client,userdata,flags,reason_code,properties):
        self.conn_gen += 1
        super()._on_connect(client,userdata,flags,reason_code,properties)
    def _on_message(self,client,userdata,msg):
        t=time.monotonic_ns(); b=bytes(msg.payload)
        rec={'seq':len(self.raw_msgs),'mono_ns':t,'conn_gen':self.conn_gen,'topic':msg.topic,'len':len(b),'data':b,
             'qos':msg.qos,'mid':getattr(msg,'mid',None),'dup':bool(getattr(msg,'dup',False)),'retain':bool(msg.retain)}
        with self.mq_lock: self.raw_msgs.append(rec)
        super()._on_message(client,userdata,msg)
    def snapshot_msgs(self):
        with self.mq_lock: return list(self.raw_msgs)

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
    iv=[]
    for s,e in intervals:
        iv.append({'start':s,'end':e,'len':e-s,'a_hex':a[s:e].hex(),'b_hex':b[s:e].hex()})
    ctx=None
    if first is not None and first<n:
        lo=max(0,first-16); hi=min(max(len(a),len(b)),first+16)
        ctx={'a_hex':a[lo:min(hi,len(a))].hex(),'b_hex':b[lo:min(hi,len(b))].hex(),'first_offset_in_window':first-lo}
    off360=None
    if len(a)>360 and len(b)>360:
        lo=max(0,360-16); hi=min(max(len(a),len(b)),360+16)
        off360={'offset':360,'a_byte':a[360],'b_byte':b[360],'equal':a[360]==b[360],
                'a_context_hex':a[lo:min(hi,len(a))].hex(),'b_context_hex':b[lo:min(hi,len(b))].hex(),'offset_in_context':360-lo}
    return {'a_len':len(a),'b_len':len(b),'length_equal':len(a)==len(b),'a_sha256':sha256(a),'b_sha256':sha256(b),
            'first_diff':first,'last_diff':last,'diff_byte_count':diff,'diff_intervals':iv,'common_prefix_len':lcp,'common_suffix_len':lcs,
            'first_diff_context16':ctx,'offset360':off360}

def write_measured(uart,data):
    t0=time.monotonic_ns()
    ret=uart.ser.write(data)
    t1=time.monotonic_ns()
    uart.ser.flush()
    t2=time.monotonic_ns()
    return {'t_before_ns':t0,'return_len':ret,'t_after_write_ns':t1,'t_after_flush_ns':t2,'input_len':len(data)}

def filter_round_msgs(msgs, conn_gen):
    up=[]; retained=[]; other=[]
    for m in msgs:
        if m['topic']!=UP_TOPIC: other.append(m); continue
        if m['retain'] or m['conn_gen']!=conn_gen: retained.append(m); continue
        up.append(m)
    return up,retained,other

def parse_stats(text):
    pipes={}; bles=[]; pubs=[]
    for l in text.splitlines():
        m=re.match(r'I \((\d+)\) diag: pipe\[(\d)\] rx=(\d+) peak=(\d+) overrun=(\d+) tx=(\d+) drop=(\d+) busy_timeout=(\d+)',l)
        if m: pipes[int(m.group(2))]={'dev_ms':int(m.group(1)),'rx':int(m.group(3)),'peak':int(m.group(4)),'overrun':int(m.group(5)),'tx':int(m.group(6)),'drop':int(m.group(7)),'busy_timeout':int(m.group(8))}
        m=re.match(r'I \((\d+)\) diag: ble_tx blocks deferred=(\d+) partial=(\d+) resumed=(\d+)',l)
        if m: bles.append({'dev_ms':int(m.group(1)),'deferred':int(m.group(2)),'partial':int(m.group(3)),'resumed':int(m.group(4))})
        m=re.search(r'MQTT_EVENT_PUBLISHED: .*dp_enq_bytes=(\d+)\s+dp_fail_bytes=(\d+)',l)
        if m:
            dm=re.match(r'I \((\d+)\)',l); pubs.append({'dev_ms':int(dm.group(1)) if dm else None,'dp_enq_bytes':int(m.group(1)),'dp_fail_bytes':int(m.group(2))})
    return pipes,bles,pubs

def latest_pipe_state(min_dev=0,timeout=45):
    dl=time.time()+timeout
    while time.time()<dl:
        txt=serial_since(0); pipes,bless,pubs=parse_stats(txt)
        sel={p:v for p,v in pipes.items() if v['dev_ms']>min_dev}
        b=[x for x in bless if x['dev_ms']>min_dev]
        if len(sel)==3 and b:
            mx=max(v['dev_ms'] for v in sel.values()); mn=min(v['dev_ms'] for v in sel.values())
            if mx-mn<1000 and abs(b[-1]['dev_ms']-mx)<1000:
                return {'pipe':sel,'ble_tx':b[-1],'puback':pubs[-1] if pubs else None}
        time.sleep(0.3)
    return None

async def wait_pipe_state(min_dev=0,timeout=45):
    return await asyncio.to_thread(latest_pipe_state,min_dev,timeout)

def stats_delta(pre,post):
    if not pre or not post: return None
    d={}
    for p in (0,1,2):
        a=pre['pipe'][p]; b=post['pipe'][p]
        d[str(p)]={k:b[k]-a[k] for k in ('rx','peak','overrun','tx','drop','busy_timeout')}
    d['ble_tx']={k:post['ble_tx'][k]-pre['ble_tx'][k] for k in ('deferred','partial','resumed')}
    if pre.get('puback') and post.get('puback'):
        d['puback']={'dp_enq_bytes':post['puback']['dp_enq_bytes']-pre['puback']['dp_enq_bytes'],
                     'dp_fail_bytes':post['puback']['dp_fail_bytes']-pre['puback']['dp_fail_bytes'],
                     'pre_dev_ms':pre['puback']['dev_ms'],'post_dev_ms':post['puback']['dev_ms']}
    return d

def save_round_raw(pair,r,p,ble_got,ble_tail,ble_got_concat,ble_tail_concat,ble_raw,mq_got, mq_tail,mq_got_msgs,mq_tail_msgs,extra_uart,t_start_ns,take_raw_global,mq_take_idx):
    rd=RAW/f'pair{pair:02d}_r{r}'; rd.mkdir(parents=True,exist_ok=True)
    (rd/'sent.bin').write_bytes(p); (rd/'extra_uart.bin').write_bytes(extra_uart)
    (rd/'ble_got.bin').write_bytes(ble_got); (rd/'ble_tail.bin').write_bytes(ble_tail)
    (rd/'ble_got_concat.bin').write_bytes(ble_got_concat); (rd/'ble_tail_concat.bin').write_bytes(ble_tail_concat); (rd/'ble_total_concat.bin').write_bytes(ble_got_concat+ble_tail_concat)
    (rd/'mqtt_got.bin').write_bytes(mq_got); (rd/'mqtt_tail.bin').write_bytes(mq_tail)
    (rd/'mqtt_got_concat.bin').write_bytes(b''.join(m['data'] for m in mq_got_msgs)); (rd/'mqtt_tail_concat.bin').write_bytes(b''.join(m['data'] for m in mq_tail_msgs)); (rd/'mqtt_total_concat.bin').write_bytes(mq_got+mq_tail)
    off=0; lines=[]
    for i,x in enumerate(ble_raw):
        lines.append(json.dumps({'round_notif_index':i,'global_seq':x['seq'],'mono_ns':x['mono_ns'],'rel_ns':x['mono_ns']-t_start_ns,'len':x['len'],'sha256':hashlib.sha256(x['data']).hexdigest(),'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen'],'window':'got' if x['seq']<take_raw_global else 'tail','offset_in_round':off,'data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False))
        off+=x['len']
    (rd/'ble_notifications.jsonl').write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
    off=0; lines=[]
    for i,x in enumerate(mq_got_msgs+mq_tail_msgs):
        lines.append(json.dumps({'round_msg_index':i,'global_seq':x['seq'],'mono_ns':x['mono_ns'],'rel_ns':x['mono_ns']-t_start_ns,'conn_gen':x['conn_gen'],'topic':x['topic'],'qos':x['qos'],'mid':x['mid'],'dup':x['dup'],'retain':x['retain'],'len':x['len'],'sha256':hashlib.sha256(x['data']).hexdigest(),'window':'got' if x['seq']<(mq_take_idx) else 'tail','offset_in_round':off,'data_b64':base64.b64encode(x['data']).decode()},ensure_ascii=False))
        off+=x['len']
    (rd/'mqtt_messages.jsonl').write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
    return rd

async def main():
    c=None; pc=None; uart=None
    # restore helper defined before any config changes
    async def restore_baseline(reason):
        nonlocal c
        try:
            if c is None or not c.cli.is_connected:
                try:
                    if c is not None: await c.close()
                except Exception: pass
                c=await open_session()
            try:
                cfg=await c.v1('config.get',{'domains':['datapipe']},timeout=15); dp=(cfg.get('data') or {}).get('datapipe') or {}
                if dp.get('saved')!={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}:
                    r=await c.v1('config.set',{'patch':{'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}},timeout=20)
                    EVCTL.add(event='restore_routes',response=mask(r),ok=bool(r.get('ok')))
            except Exception as e: EVCTL.add(event='restore_routes_error',error=f'{type(e).__name__}: {e}')
            try:
                cfgm=await c.v1('config.get',{'domains':['mqtt']},timeout=15); mq=(cfgm.get('data') or {}).get('mqtt') or {}
                if not (mq.get('mqtt_backend')=='tb_selfhost' and mq.get('mqtt_port')==21883 and mq.get('mqtt_token_set') is True):
                    rt=await restore_tb(c); EVCTL.add(event='restore_tb',**rt)
            except Exception as e: EVCTL.add(event='restore_tb_error',error=f'{type(e).__name__}: {e}')
            EVCTL.add(event='restore_done',reason=reason)
        except Exception as e:
            EVCTL.add(event='restore_fatal',reason=reason,error=f'{type(e).__name__}: {e}')
    try:
        # connect BLE diagnostic
        addr=env('IOTHUB_BLE_ADDR',required=True); serial_start=serial_size()
        cli=BleakClient(addr,timeout=15); await cli.connect()
        c=DiagBleClient(cli,addr); c.conn_gen=1
        await cli.start_notify(CMD_TX,c._on_cmd); await cli.start_notify(DATA_TX,c._on_data)
        await asyncio.sleep(0.15); await c.login()
        await check_identity(c,EVCTL)
        st=await c.v1('device.status',{},timeout=15); sd=st.get('data') or {}
        seg=serial_since(serial_start)
        policy=[l for l in seg.splitlines() if 'conn params policy' in l or 'central connected' in l or 'data TX subscribe' in l]
        EVCTL.add(event='ble_connection',ble=sd.get('ble'),mtu=(sd.get('ble') or {}).get('mtu'),uptime_ms=sd.get('uptime_ms'),reset_reason=sd.get('reset_reason'),
                  subscription_generation=c.subscription_generation,conn_gen=c.conn_gen,policy_lines=policy)
        # custom MQTT connect/subscribe BEFORE device backend switch; record retained/pre messages
        pc=DiagMqttPc(env('IOTHUB_CUSTOM_HOST',required=True),int(env('IOTHUB_CUSTOM_PORT','1883')),name='r10dual')
        pc.connect(8)
        suback=pc.subscribe(UP_TOPIC,1,5)
        await asyncio.sleep(0.4)
        pre_msgs=pc.snapshot_msgs()
        retained=[m for m in pre_msgs if m['retain']]
        EVCTL.add(event='mqtt_preflight',suback=suback,conn_gen=pc.conn_gen,up_topic=UP_TOPIC,retained_count=len(retained),
                  retained=[{'seq':m['seq'],'len':m['len'],'sha256':sha256(m['data']),'qos':m['qos'],'mid':m['mid'],'dup':m['dup'],'retain':m['retain'],'data_b64':base64.b64encode(m['data']).decode()} for m in retained],
                  pre_test_msg_count=len(pre_msgs))
        # ensure no residual upstream messages other than retained (if any pre-test non-retained record separately)
        pre_nonret=[m for m in pre_msgs if not m['retain']]
        if pre_nonret:
            EVCTL.add(event='pre_test_nonretained_messages',count=len(pre_nonret),messages=[{'seq':m['seq'],'len':m['len'],'sha256':sha256(m['data'])} for m in pre_nonret])
        sw=await ensure_custom(c); EVCTL.add(event='custom_backend',**sw)
        dp=await set_routes_ble(c,6,0,0,'DUAL_route_6_0_0',EVCTL)
        await asyncio.sleep(0.3)
        # verify saved==effective==6/0/0 and loopback false again (set_routes_ble already records readback)
        cfgv=await c.v1('config.get',{'domains':['datapipe']},timeout=15); dpv=(cfgv.get('data') or {}).get('datapipe') or {}
        if not (dpv.get('saved')=={'data_route_uart1':6,'data_route_ble':0,'data_route_mqtt':0} and dpv.get('effective')==dpv.get('saved') and dpv.get('loopback') is False):
            raise RuntimeError(f'route 6/0/0 readback mismatch: {dpv}')
        # UART adapter init
        uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
        if int(uart.ser.baudrate)!=115200 or uart.ser.bytesize!=8 or uart.ser.parity!='N' or uart.ser.stopbits!=1:
            raise RuntimeError('host UART configure mismatch')
        # verify payload hashes before any send
        for r,tag,seed,esh in EXPECT:
            p0=make_payload(4096,tag,seed=seed)
            if sha256(p0)!=esh: raise RuntimeError(f'payload hash mismatch round {r}: {sha256(p0)} != {esh}')
        # wait pre periodic snapshot (same boot) before sending
        pre_stat=await wait_pipe_state(0,45)
        EVCTL.add(event='stats_pre',snapshot=pre_stat,available=pre_stat is not None)
        # ensure ends quiet before start marker
        await asyncio.sleep(0.5)
        c.clear_data(); pre_ble=c.take_data()
        pre_mq=pc.snapshot_msgs()
        EVCTL.add(event='pre_test_drain',ble_len=len(pre_ble),ble_sha256=sha256(pre_ble),mq_count=len(pre_mq),mq_lens=[m['len'] for m in pre_mq],
                  start_ble_raw_seq=len(c.raw_notifs),start_mq_seq=len(pre_mq))
        fail=None; completed_pairs=0; rounds=[]; ok_rounds=0
        for pair in range(3):
            pair_recs=[]
            for r,tag,seed,esh in EXPECT:
                p=make_payload(4096,tag,seed=seed)
                rd=RAW/f'pair{pair:02d}_r{r}'
                c.clear_data(); await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
                raw_start=len(c.raw_notifs); mq_start=len(pc.snapshot_msgs())
                t_start_ns=time.monotonic_ns()
                winfo=await asyncio.to_thread(write_measured,uart,p)
                deadline=t_start_ns+25_000_000_000
                ble_reached=None; mq_reached=None; timeout=False
                while time.monotonic_ns()<deadline:
                    if ble_reached is None and len(c.data_buf)>=4096: ble_reached=time.monotonic_ns()
                    if mq_reached is None:
                        msgs_now=filter_round_msgs(pc.snapshot_msgs()[mq_start:],pc.conn_gen)[0]
                        if sum(m['len'] for m in msgs_now)>=4096: mq_reached=time.monotonic_ns()
                    if ble_reached is not None and mq_reached is not None: break
                    await asyncio.sleep(0.002)
                if ble_reached is None or mq_reached is None: timeout=True
                if not timeout:
                    target=max(ble_reached,mq_reached)+1_000_000_000
                    rem=(target-time.monotonic_ns())/1e9
                    if rem>0: await asyncio.sleep(rem)
                else:
                    await asyncio.sleep(1.0)
                ble_got=c.take_data(); take_ns=time.monotonic_ns(); take_raw_global=len(c.raw_notifs); mq_take_idx=len(pc.snapshot_msgs())
                extra_uart=await asyncio.to_thread(uart.read_for,1.0)
                ble_tail_now=c.take_data(); mq_end_now=len(pc.snapshot_msgs())
                # snapshot raw slices
                ble_raw_got=c.raw_notifs[raw_start:take_raw_global]
                ble_got_concat=b''.join(x['data'] for x in ble_raw_got)
                mq_all_now=pc.snapshot_msgs()
                mq_got_msgs,ret_got,other_got=filter_round_msgs(mq_all_now[mq_start:mq_take_idx],pc.conn_gen)
                mq_got=b''.join(m['data'] for m in mq_got_msgs)
                # Note mq_end_now is MQTT msg index; BLE raw end tracked separately
                ble_raw_end_now=len(c.raw_notifs)
                ble_raw_tail_now=c.raw_notifs[take_raw_global:ble_raw_end_now]
                ble_tail_now_concat=b''.join(x['data'] for x in ble_raw_tail_now)
                mq_tail_now_msgs,ret_tail_now,other_tail_now=filter_round_msgs(mq_all_now[mq_take_idx:mq_end_now],pc.conn_gen)
                mq_tail_now=b''.join(m['data'] for m in mq_tail_now_msgs)
                # check failure before round-gap sleep
                ble_ok=bool(len(ble_got)==4096 and ble_got==p)
                ble_cb_vs_got=analyze_pair(ble_got_concat,ble_got)
                mq_ok=bool(len(mq_got)==4096 and mq_got==p)
                tail_now_ok=bool(len(ble_tail_now)==0 and ble_tail_now_concat==ble_tail_now and len(mq_tail_now)==0 and len(extra_uart)==0)
                pre_ok=bool(winfo['return_len']==4096 and not timeout and ble_ok and mq_ok and ble_cb_vs_got['length_equal'] and ble_cb_vs_got['first_diff'] is None and tail_now_ok and c.cli.is_connected and pc.connected.is_set())
                if pre_ok:
                    await asyncio.sleep(0.2)
                    ble_tail_gap=c.take_data(); ble_raw_end=len(c.raw_notifs); mq_end=len(pc.snapshot_msgs())
                    ble_tail=ble_tail_now+ble_tail_gap; mq_tail_msgs_all,ret_tail,other_tail=filter_round_msgs(pc.snapshot_msgs()[mq_take_idx:mq_end],pc.conn_gen)
                    mq_tail=b''.join(m['data'] for m in mq_tail_msgs_all)
                    ble_raw_tail=c.raw_notifs[take_raw_global:ble_raw_end]
                    ble_tail_concat=b''.join(x['data'] for x in ble_raw_tail)
                    tail_ok=bool(len(ble_tail)==0 and ble_tail_concat==ble_tail and len(mq_tail)==0)
                else:
                    ble_tail_gap=b''; ble_raw_end=ble_raw_end_now; mq_end=mq_end_now
                    ble_tail=ble_tail_now; mq_tail= mq_tail_now; ble_tail_concat=ble_tail_now_concat; mq_tail_msgs_all=mq_tail_now_msgs; ble_raw_tail=ble_raw_tail_now; tail_ok=tail_now_ok
                    mq_got_msgs=mq_got_msgs; mq_tail_msgs_all=mq_tail_now_msgs
                ble_raw_round=c.raw_notifs[raw_start:ble_raw_end]
                rd=save_round_raw(pair,r,p,ble_got,ble_tail,ble_got_concat,ble_tail_concat,ble_raw_round,mq_got, mq_tail,mq_got_msgs,mq_tail_msgs_all,extra_uart,t_start_ns,take_raw_global,mq_take_idx)
                sent_vs_ble=analyze_pair(p,ble_got); sent_vs_mqtt=analyze_pair(p,mq_got); ble_vs_mqtt=analyze_pair(ble_got,mq_got)
                # exact callback reached times from raw timestamps
                cum=0; ble_cb_reach=None
                for x in ble_raw_got:
                    cum+=x['len']
                    if ble_cb_reach is None and cum>=4096: ble_cb_reach=x['mono_ns']
                cum=0; mq_cb_reach=None
                for m in mq_got_msgs:
                    cum+=m['len']
                    if mq_cb_reach is None and cum>=4096: mq_cb_reach=m['mono_ns']
                ok=bool(pre_ok and tail_ok and sent_vs_ble['length_equal'] and sent_vs_ble['first_diff'] is None and sent_vs_mqtt['length_equal'] and sent_vs_mqtt['first_diff'] is None and ble_vs_mqtt['length_equal'] and ble_vs_mqtt['first_diff'] is None)
                ble_meta=[{'round_notif_index':i,'global_seq':x['seq'],'len':x['len'],'rel_ns':x['mono_ns']-t_start_ns,'sha16':sha256(x['data'])[:16],'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen'],'window':'got' if x['seq']<take_raw_global else 'tail'} for i,x in enumerate(ble_raw_round)]
                mq_meta=[{'round_msg_index':i,'global_seq':m['seq'],'rel_ns':m['mono_ns']-t_start_ns,'len':m['len'],'sha16':sha256(m['data'])[:16],'qos':m['qos'],'mid':m['mid'],'dup':m['dup'],'retain':m['retain'],'conn_gen':m['conn_gen'],'window':'got' if m['seq']<mq_take_idx else 'tail','data_b64':base64.b64encode(m['data']).decode()} for i,m in enumerate(mq_got_msgs+mq_tail_msgs_all)]
                rec={'event':'dual_round','pair':pair,'pair_index_1based':pair+1,'round':r,'expected_sha256':esh,'t_start_ns':t_start_ns,'write':winfo,
                     'timeout':timeout,'ble_reached_rel_ns':(ble_reached-t_start_ns if ble_reached is not None else None),'mqtt_reached_rel_ns':(mq_reached-t_start_ns if mq_reached is not None else None),
                     'ble_cb_reached_rel_ns':(ble_cb_reach-t_start_ns if ble_cb_reach is not None else None),'mqtt_cb_reached_rel_ns':(mq_cb_reach-t_start_ns if mq_cb_reach is not None else None),
                     'take_rel_ns':take_ns-t_start_ns,'extra_uart_len':len(extra_uart),'extra_uart_sha256':sha256(extra_uart),
                     'ble_got_len':len(ble_got),'ble_got_sha256':sha256(ble_got),'ble_tail_len':len(ble_tail),'ble_callback_concat_len':len(ble_got_concat),'ble_callback_concat_sha256':sha256(ble_got_concat),
                     'mqtt_got_len':len(mq_got),'mqtt_got_sha256':sha256(mq_got),'mqtt_tail_len':len(mq_tail),'mqtt_got_msg_count':len(mq_got_msgs),'mqtt_tail_msg_count':len(mq_tail_msgs_all),
                     'ble_callback_vs_got':ble_cb_vs_got,'ble_tail_vs_concat':analyze_pair(ble_tail_concat,ble_tail),'mqtt_tail_vs_concat':analyze_pair(b''.join(m['data'] for m in mq_tail_msgs_all),mq_tail),
                     'sent_vs_ble':sent_vs_ble,'sent_vs_mqtt':sent_vs_mqtt,'ble_vs_mqtt':ble_vs_mqtt,
                     'ble_callback_concat_equals_got':bool(ble_got_concat==ble_got),'retained_in_window':[{'seq':m['seq'],'len':m['len'],'sha256':sha256(m['data'])} for m in (ret_got+ret_tail)],
                     'ble_notification_count':len(ble_raw_round),'ble_notifications':ble_meta,'mqtt_messages':mq_meta,
                     'ble_connected':c.cli.is_connected,'mqtt_connected':pc.connected.is_set(),'raw_dir':str(rd),'ok':ok,
                     'branch':('both_ok' if ok else 'failure')}
                EV.add(**rec); pair_recs.append(rec); rounds.append(rec)
                if ok: ok_rounds+=1
                print('DUAL pair',pair+1,'r',r,'ok',ok,'ble',len(ble_got),'mqtt',len(mq_got),'ble_fd',sent_vs_ble['first_diff'],'mqtt_fd',sent_vs_mqtt['first_diff'],'tailB',len(ble_tail),'tailM',len(mq_tail),'mqmsgs',len(mq_got_msgs),flush=True)
                if not ok:
                    fail=rec; print('FIRST_FAILURE pair',pair+1,'r',r,'timeout',timeout,'ble_ok',ble_ok,'mq_ok',mq_ok,'tail_ok',tail_ok,'raw',rd,flush=True); break
            if fail: break
            completed_pairs+=1
        # collect post stats snapshot
        end_dev=await status_up(c)
        post_stat=await wait_pipe_state(end_dev,45)
        if post_stat is None:
            # fall back to last valid after test start marker maybe none
            post_stat=None
        # wait briefly for puback stats if needed
        await asyncio.sleep(0.5)
        # parse latest pub stats even if snapshot missing
        txt=serial_since(0); pipes,bless,pubs=parse_stats(txt)
        if pubs:
            if post_stat is None: post_stat={'pipe':{},'ble_tx':None,'puback':pubs[-1]}
            elif post_stat.get('puback') is None: post_stat['puback']=pubs[-1]
            elif (post_stat['puback']['dp_enq_bytes']-(pre_stat['puback']['dp_enq_bytes'] if pre_stat and pre_stat.get('puback') else 0)) < ok_rounds*4096:
                # allow later puback if refreshed
                if pubs[-1]['dp_enq_bytes']>post_stat['puback']['dp_enq_bytes']: post_stat['puback']=pubs[-1]
        delta=stats_delta(pre_stat,post_stat) if pre_stat and post_stat else None
        expected=ok_rounds*4096
        stats_ok=False
        if delta and all(k in delta for k in ('0','1','2')):
            stats_ok=bool(delta['0']['rx']==expected and delta['1']['tx']==expected and delta['2']['tx']==expected and
                          delta['0']['overrun']==0 and delta['0']['drop']==0 and delta['0']['busy_timeout']==0 and
                          delta['1']['drop']==0 and delta['1']['busy_timeout']==0 and delta['2']['drop']==0 and delta['2']['busy_timeout']==0 and
                          delta.get('puback',{}).get('dp_enq_bytes')==expected and delta.get('puback',{}).get('dp_fail_bytes')==0)
        EVCTL.add(event='stats_post',pre=pre_stat,post=post_stat,delta=delta,expected=expected,actual_ok_rounds=ok_rounds,
                  host_ble_received=sum(r['ble_got_len'] for r in rounds),host_mqtt_received=sum(r['mqtt_got_len'] for r in rounds),
                  stats_ok=stats_ok,completed_pairs=completed_pairs,rounds_started=len(rounds),failed=fail is not None)
        overall=bool(not fail and completed_pairs==3 and ok_rounds==6 and stats_ok)
        EVCTL.add(event='dual_summary',phase='round10_dual_6_0_0',completed_pairs=completed_pairs,rounds_started=len(rounds),rounds_ok=ok_rounds,
                  failed=fail is not None,failed_pair=(fail.get('pair') if fail else None),failed_round=(fail.get('round') if fail else None),
                  stats_ok=stats_ok,overall_ok=overall,
                  branch=('both_ok' if overall else ('failure' if fail else 'stats_anomaly')),
                  independent_wire_observation='NOT_AVAILABLE (no passive GPIO/HCI capture)')
        print('SUMMARY overall',overall,'pairs',completed_pairs,'rounds_ok',ok_rounds,'stats_ok',stats_ok,'failed',fail is not None,'delta',delta,flush=True)
    finally:
        if uart is not None:
            try: uart.close()
            except Exception: pass
        await restore_baseline('script_end')
        if pc is not None:
            try: pc.close()
            except Exception: pass
        if c is not None:
            try: await c.close()
            except Exception: pass
asyncio.run(main())
