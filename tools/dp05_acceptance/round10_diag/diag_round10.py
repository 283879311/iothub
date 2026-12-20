import asyncio, sys, json, time, hashlib, base64, serial, re, os
from pathlib import Path
from bleak import BleakClient
sys.path.insert(0, '/tmp/dp07c-diag-20261220')
from dp07a_lib import *

EV=Evidence('/tmp/dp07c-diag-20261220/evidence/diag_rounds.jsonl', reset=True)
EVCTL=Evidence('/tmp/dp07c-diag-20261220/evidence/diag_control.jsonl', reset=True)
RAW=Path('/tmp/dp07c-diag-20261220/evidence/raw'); RAW.mkdir(parents=True, exist_ok=True)
EXPECT=[
 (0, 'R10|A|u2b|R0|', 'r10a-u2b-0', '7679dcea93e699266158f921b364a138b4efabfa6bbb84196aea2b514401c39e'),
 (1, 'R10|A|u2b|R1|', 'r10a-u2b-1', 'cb6a74711b61c445b2ce97ed1260947da4689050636ec193c4e8e93ef4dea7a4'),
]

class DiagBleClient(BleClient):
    def __init__(self, cli, address):
        super().__init__(cli, address)
        self.raw_notifs=[]; self.conn_gen=0
    def _on_data(self, _c, data):
        t=time.monotonic_ns(); b=bytes(data)
        self.raw_notifs.append({'seq':len(self.raw_notifs),'mono_ns':t,'len':len(b),'data':b,
                                'sub_gen':self.subscription_generation,'conn_gen':self.conn_gen})
        super()._on_data(_c,data)

def analyze(sent, got):
    n=min(len(sent),len(got)); intervals=[]; start=None; diff_count=0
    for i in range(n):
        if sent[i]!=got[i]:
            diff_count+=1
            if start is None: start=i
        elif start is not None:
            intervals.append([start,i]); start=None
    if start is not None: intervals.append([start,n])
    first=intervals[0][0] if intervals else (None if len(sent)==len(got) else n)
    last=None
    for i in range(n-1,-1,-1):
        if sent[i]!=got[i]: last=i; break
    lcp=0
    while lcp<n and sent[lcp]==got[lcp]: lcp+=1
    lcs=0
    while lcs<n and sent[len(sent)-1-lcs]==got[len(got)-1-lcs]: lcs+=1
    ctx_s=None; ctx_g=None; first_in_ctx=None
    if first is not None and first<n:
        lo=max(0,first-16); hi=min(max(len(sent),len(got)),first+16)
        ctx_s=sent[lo:min(hi,len(sent))].hex(); ctx_g=got[lo:min(hi,len(got))].hex(); first_in_ctx=first-lo
    shift_candidates=[]
    if first is not None and first<n:
        for flen in (16,8,4):
            if first+flen<=len(got):
                frag=got[first:first+flen]
                idx=sent.find(frag)
                if idx>=0 and idx!=first:
                    shift_candidates.append({'frag_len':flen,'found_in_sent_at':idx,'shift':idx-first})
                break
    return {'sent_len':len(sent),'got_len':len(got),'length_equal':len(sent)==len(got),
            'sent_sha256':sha256(sent),'got_sha256':sha256(got),'first_diff':first,'last_diff':last,
            'diff_byte_count':diff_count,'diff_intervals':intervals,'common_prefix_len':lcp,'common_suffix_len':lcs,
            'first_diff_context16_before_after':{'sent_hex':ctx_s,'got_hex':ctx_g,'first_offset_in_context':first_in_ctx},
            'shift_candidates':shift_candidates}

def measured_write(uart, data):
    t_before=time.monotonic_ns()
    ret=uart.ser.write(data)
    t_after=time.monotonic_ns()
    uart.ser.flush()
    t_flush=time.monotonic_ns()
    return {'t_before_ns':t_before,'return_len':ret,'t_after_write_ns':t_after,'t_after_flush_ns':t_flush,'input_len':len(data)}

async def wait_ble_monitor_diag(c, n, timeout=15.0):
    t0=time.monotonic_ns(); dl=t0+int(timeout*1e9); reached_ns=None
    while time.monotonic_ns()<dl and len(c.data_buf)<n:
        await asyncio.sleep(0.002)
    if len(c.data_buf)>=n:
        reached_ns=time.monotonic_ns()
        await asyncio.sleep(1.0)
    got=c.take_data()
    take_ns=time.monotonic_ns()
    take_raw_count=len(c.raw_notifs)
    return got, reached_ns, take_ns, take_raw_count

def save_round_raw(pair, r, p, got, tail, got_concat, tail_concat, raw_round, t_start_ns, take_raw_global):
    rd=RAW/f'pair{pair:02d}_r{r}'
    rd.mkdir(parents=True,exist_ok=True)
    (rd/'sent.bin').write_bytes(p)
    (rd/'got.bin').write_bytes(got)
    (rd/'tail.bin').write_bytes(tail)
    (rd/'got_concat.bin').write_bytes(got_concat)
    (rd/'tail_concat.bin').write_bytes(tail_concat)
    (rd/'total_concat.bin').write_bytes(got_concat+tail_concat)
    notif_lines=[]; off=0
    for idx,x in enumerate(raw_round):
        rec={'round_notif_index':idx,'global_seq':x['seq'],'mono_ns':x['mono_ns'],'rel_ns':x['mono_ns']-t_start_ns,
             'len':x['len'],'sha256':hashlib.sha256(x['data']).hexdigest(),'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen'],
             'window':'got' if x['seq']<take_raw_global else 'tail','offset_in_round':off,'data_b64':base64.b64encode(x['data']).decode()}
        notif_lines.append(json.dumps(rec,ensure_ascii=False)); off+=x['len']
    (rd/'notifications.jsonl').write_text('\n'.join(notif_lines)+('\n' if notif_lines else ''),encoding='utf-8')
    return rd

def first_diff_notif(raw_round, take_raw_global, first_diff):
    if first_diff is None: return None
    off=0
    for idx,x in enumerate(raw_round):
        if x['seq']>=take_raw_global: break
        if off <= first_diff < off+x['len']:
            return {'round_notif_index':idx,'global_seq':x['seq'],'offset_in_notif':first_diff-off,'notif_len':x['len'],
                    'notif_sha256':hashlib.sha256(x['data']).hexdigest(),
                    'window':'got','global_offset_start':off}
        off+=x['len']
    return None

async def run_round(c, uart, pair, r, p, expected_sha):
    rdir=RAW/f'pair{pair:02d}_r{r}'
    c.clear_data(); lm=c.data_log_mark()
    await asyncio.to_thread(uart.flush_input); await asyncio.sleep(0.02)
    raw_start=len(c.raw_notifs)
    t_start_ns=time.monotonic_ns()
    write_info=await asyncio.to_thread(measured_write,uart,p)
    got,reached_ns,take_ns,take_raw_global=await wait_ble_monitor_diag(c,4096,15.0)
    extra_uart=await asyncio.to_thread(uart.read_for,1.0)
    tail_now=c.take_data(); tail_now_ns=time.monotonic_ns(); raw_end_now=len(c.raw_notifs)
    # Evaluate got immediately; original failure path did not sleep round gap.
    got_an=analyze(p,got)
    got_raw_raw=c.raw_notifs[raw_start:take_raw_global]
    got_raw=[x for x in got_raw_raw]
    got_concat=b''.join(x['data'] for x in got_raw)
    tail_raw_now=[x for x in c.raw_notifs[take_raw_global:raw_end_now]]
    tail_now_concat=b''.join(x['data'] for x in tail_raw_now)
    write_ok=(write_info['return_len']==len(p))
    timeout=(reached_ns is None)
    got_exact=bool(len(got)==len(p) and got==p)
    concat_got_ok=bool(got_concat==got)
    tail_now_ok=bool(len(tail_now)==0 and tail_now_concat==tail_now)
    pre_fail=not (write_ok and not timeout and got_exact and concat_got_ok and tail_now_ok)
    if not pre_fail:
        await asyncio.sleep(0.2)
        tail_gap=c.take_data(); tail_gap_ns=time.monotonic_ns(); raw_end=len(c.raw_notifs)
        tail=tail_now+tail_gap
        tail_raw=[x for x in c.raw_notifs[take_raw_global:raw_end]]
        tail_concat=b''.join(x['data'] for x in tail_raw)
        tail_ok=bool(len(tail)==0 and tail_concat==tail)
    else:
        raw_end=raw_end_now; tail=tail_now; tail_gap=b''; tail_gap_ns=None
        tail_raw=tail_raw_now; tail_concat=tail_now_concat; tail_ok=tail_now_ok
    raw_round=c.raw_notifs[raw_start:raw_end]
    total_concat=got_concat+tail_concat
    # save raw before further processing
    rd=save_round_raw(pair,r,p,got,tail,got_concat,tail_concat,raw_round,t_start_ns,take_raw_global)
    (rd/'extra_uart.bin').write_bytes(extra_uart)
    # other-round comparisons
    other_p=None
    for er, et, es, eh in EXPECT:
        if er!=r:
            other_p=make_payload(4096,et,seed=es)
    other_an=analyze(other_p,got) if other_p is not None else None
    first_notif=first_diff_notif(raw_round,take_raw_global,got_an['first_diff'])
    tail_an=analyze(b'',tail) if False else {'tail_len':len(tail),'tail_sha256':sha256(tail),'tail_tail_concat_len':len(tail_now_concat),'tail_gap_len':len(tail_gap)}
    notif_summary=[{'round_notif_index':i,'global_seq':x['seq'],'len':x['len'],'rel_ns':x['mono_ns']-t_start_ns,'sha16':sha256(x['data'])[:16],'sub_gen':x['sub_gen'],'conn_gen':x['conn_gen'],'window':'got' if x['seq']<take_raw_global else 'tail'} for i,x in enumerate(raw_round)]
    ok=bool(write_ok and not timeout and got_exact and concat_got_ok and tail_ok and got_an['length_equal'] and len(got)==4096)
    rec={'event':'diag_round','pair':pair,'pair_index_1based':pair+1,'round':r,'tag':EXPECT[r][1],'expected_sha256':expected_sha,
         't_start_ns':t_start_ns,'write':write_info,'reached_rel_ns':(reached_ns-t_start_ns if reached_ns is not None else None),
         'take_rel_ns':take_ns-t_start_ns,'tail_now_rel_ns':tail_now_ns-t_start_ns,'tail_gap_rel_ns':(tail_gap_ns-t_start_ns if tail_gap_ns is not None else None),
         'extra_uart_len':len(extra_uart),'extra_uart_sha256':sha256(extra_uart),'write_ok':write_ok,'timeout':timeout,'got_exact':got_exact,'concat_got_ok':concat_got_ok,
         'tail_ok':tail_ok,'tail_now_len':len(tail_now),'tail_gap_len':len(tail_gap),'tail_concat_ok':bool(tail_concat==tail),
         'application_compare_frame':{'source':'got_from_wait_ble_monitor','len':len(got),'sha256':sha256(got)},
         'sent_frame':{'len':len(p),'sha256':sha256(p)},'got_frame':{'len':len(got),'sha256':sha256(got)},
         'got_concat':{'len':len(got_concat),'sha256':sha256(got_concat)},'tail_concat':{'len':len(tail_concat),'sha256':sha256(tail_concat)},
         'total_concat':{'len':len(total_concat),'sha256':sha256(total_concat)},
         'got_vs_sent':got_an,'got_vs_other_round':other_an,'tail_summary':tail_an,
         'first_diff_notification':first_notif,'notification_count_round':len(raw_round),
         'notifications_summary':notif_summary,'raw_dir':str(rd),'ok':ok,'extra_ble_explicit_len':len(tail)}
    EV.add(**rec)
    print('DIAG pair',pair+1,'r',r,'ok',ok,'sent',len(p),'got',len(got),'tail',len(tail),'first_diff',got_an['first_diff'],'diffbytes',got_an['diff_byte_count'],'ret',write_info['return_len'],'reached_rel_ns',rec['reached_rel_ns'],'notif',len(raw_round),flush=True)
    if not ok:
        print('FIRST_FAILURE raw_dir',rd,'got_sha',got_an['got_sha256'],'first_diff_notif',first_notif,flush=True)
    return rec,rd

async def main():
    # connect with diagnostic callback
    addr=env('IOTHUB_BLE_ADDR',required=True)
    serial_start=serial_size()
    cli=BleakClient(addr,timeout=15); await cli.connect()
    c=DiagBleClient(cli,addr); c.conn_gen=1
    await cli.start_notify(CMD_TX,c._on_cmd); await cli.start_notify(DATA_TX,c._on_data)
    await asyncio.sleep(0.15); await c.login()
    await check_identity(c,EVCTL)
    st=await c.v1('device.status',{},timeout=15); sd=st.get('data') or {}
    await asyncio.sleep(0.2); seg=serial_since(serial_start)
    policy=[l for l in seg.splitlines() if 'conn params policy' in l or 'central connected' in l or 'data TX subscribe' in l]
    EVCTL.add(event='connection_info',ble=sd.get('ble'),uptime_ms=sd.get('uptime_ms'),reset_reason=sd.get('reset_reason'),
              mtu=((sd.get('ble') or {}).get('mtu')),subscription_generation=c.subscription_generation,conn_gen=c.conn_gen,
              policy_lines=policy,stack=sd.get('stack'))
    sw=await ensure_custom(c); EVCTL.add(event='custom_backend',**sw)
    await set_routes_ble(c,2,0,0,'DIAG_u2b_route',EVCTL)
    await asyncio.sleep(0.2)
    uart=Uart(env('IOTHUB_UART_PORT','/dev/ttyUSB1')); uart.configure(115200,8,'none',1)
    # Verify expected payload hashes before any send
    for r,tag,seed,esh in EXPECT:
        p=make_payload(4096,tag,seed=seed)
        if sha256(p)!=esh:
            EVCTL.add(event='payload_hash_mismatch',round=r,got=sha256(p),expected=esh); raise RuntimeError('payload hash mismatch')
    fail=None; completed_pairs=0; rounds=[]
    try:
        for pair in range(5):
            pair_recs=[]
            for r,tag,seed,esh in EXPECT:
                p=make_payload(4096,tag,seed=seed)
                rec,rd=await run_round(c,uart,pair,r,p,esh)
                rounds.append(rec); pair_recs.append(rec)
                if not rec['ok']:
                    fail=rec; break
            if fail: break
            completed_pairs+=1
            await asyncio.sleep(0.2)
        EVCTL.add(event='diag_summary',phase='round10_diag_u2b',completed_pairs=completed_pairs,total_rounds=len(rounds),
                  first_pair_ok=bool(rounds and rounds[0].get('ok') and len(rounds)>1 and rounds[1].get('ok')),
                  failed=fail is not None,failed_pair=(fail.get('pair') if fail else None),failed_round=(fail.get('round') if fail else None),
                  independent_wire_observation='NOT_AVAILABLE (no passive GPIO/HCI capture authorized in this environment; ser.write return is not line-level proof)')
        print('SUMMARY completed_pairs',completed_pairs,'failed',fail is not None,'rounds',len(rounds),flush=True)
    finally:
        uart.close()
        # restore routes and TB baseline regardless of outcome
        try:
            cfg=await c.v1('config.get',{'domains':['datapipe']},timeout=15); dp=(cfg.get('data') or {}).get('datapipe') or {}
            if dp.get('saved')!={'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}:
                r=await c.v1('config.set',{'patch':{'data_route_uart1':2,'data_route_ble':5,'data_route_mqtt':2}},timeout=20)
                EVCTL.add(event='restore_routes',response=mask(r),ok=bool(r.get('ok')))
        except Exception as e:
            EVCTL.add(event='restore_routes_error',error=f'{type(e).__name__}: {e}')
        try:
            cfgm=await c.v1('config.get',{'domains':['mqtt']},timeout=15); mq=(cfgm.get('data') or {}).get('mqtt') or {}
            if not (mq.get('mqtt_backend')=='tb_selfhost' and mq.get('mqtt_port')==21883 and mq.get('mqtt_token_set') is True):
                rt=await restore_tb(c); EVCTL.add(event='restore_tb',**rt)
        except Exception as e:
            EVCTL.add(event='restore_tb_error',error=f'{type(e).__name__}: {e}')
        # capture any post-stop BLE tail before close
        try:
            await asyncio.sleep(0.2); post_tail=c.take_data()
            EVCTL.add(event='post_stop_tail',len=len(post_tail),sha256=sha256(post_tail),connected=c.cli.is_connected)
        except Exception as e: EVCTL.add(event='post_stop_tail_error',error=str(e))
        try: await c.close()
        except Exception: pass
asyncio.run(main())
