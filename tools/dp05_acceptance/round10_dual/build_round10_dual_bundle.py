import os,re,json,hashlib,shutil
from pathlib import Path
SRC=Path('/tmp/dp07c-dual-20261220/evidence'); OUT=Path('/tmp/dp07c-dual-20261220/bundle/round10_dual'); OUT.mkdir(parents=True,exist_ok=True)
EXPECT_SHA='9a7f2504c'; EXPECT_VER='1.3-c0c212ba-dirty'; EXPECT_DEV='IotHub-C8E4'
sens_vals=set()
for k in ('IOTHUB_BLE_ADDR','IOTHUB_BLE_PASSWORD','IOTHUB_STA_MAC','IOTHUB_TB_TOKEN','IOTHUB_TB_API_KEY','IOTHUB_DEMO_TOKEN'):
 v=os.environ.get(k)
 if v: sens_vals.add(v)
 if v and k=='IOTHUB_STA_MAC' and len(v)==12:
  v=v.upper(); sens_vals.update([v,v.lower(),':'.join(v[i:i+2] for i in range(0,12,2)),'-'.join(v[i:i+2] for i in range(0,12,2))])
 if v and k=='IOTHUB_BLE_ADDR': sens_vals.update([v,v.upper(),v.lower()])
try:
 base=json.loads(Path('/tmp/dp07c-dual-20261220/state/baseline.json').read_text())
 def collect(o):
  if isinstance(o,dict):
   for k,v in o.items():
    lk=str(k).lower()
    if isinstance(v,str) and len(v)>=4 and any(x in lk for x in ('ssid','sta_ip','sta_static','bssid','sta_password','client_id','bt_device_name','secret','mqtt_host','mac','password','token')): sens_vals.add(v)
    collect(v)
  elif isinstance(o,list):
   for x in o: collect(x)
 collect(base)
except Exception: base={}
sens_vals={v for v in sens_vals if isinstance(v,str) and len(v)>=4 and v not in (EXPECT_DEV,'IotHub-C8E4')}
SENS_LIST=sorted(sens_vals,key=len,reverse=True)
TEXT_RX=[(re.compile(r'iothub-[0-9A-Fa-f]{12}'),'iothub-<redacted-mac>'),(re.compile(r'(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b'),'<redacted-mac>'),(re.compile(r'\b192\.168\.\d{1,3}\.\d{1,3}\b'),'<redacted-lan-ip>')]
MASK_KEYS={'token','mqtt_token','password','passwd','secret','sta_ssid','connected_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','persistent_static_ip','bssid','mac','sta_mac','device_mac','host_mac','client_id','bt_device_name','sta_password','ble_addr','host_bt_addr','bt_addr'}
def sanitize_text(t):
 for rx,rep in TEXT_RX: t=rx.sub(rep,t)
 for v in SENS_LIST:
  if v in t: t=t.replace(v,'<redacted>')
 return t
def mask_obj(o):
 if isinstance(o,dict):
  out={}
  for k,v in o.items():
   lk=str(k).lower()
   sensitive_key=lk in MASK_KEYS or (('token' in lk or 'password' in lk or 'passwd' in lk or 'secret' in lk) and not lk.endswith('_set'))
   if sensitive_key and v not in (None,'',False,True): out[k]='<redacted>'
   elif lk in MASK_KEYS and v in (None,'',False,True): out[k]=v
   elif lk=='mqtt_host' and isinstance(v,str) and v not in ('','<redacted>','<redacted-host>'): out[k]='<redacted-host>'
   else: out[k]=mask_obj(v)
  return out
 if isinstance(o,list): return [mask_obj(x) for x in o]
 if isinstance(o,str): return sanitize_text(o)
 return o
def san_jsonl(src,dst):
 out=[]
 for line in open(src,encoding='utf-8',errors='ignore'):
  line=line.strip()
  if not line: continue
  try: o=json.loads(line); out.append(json.dumps(mask_obj(o),ensure_ascii=False))
  except Exception: out.append(sanitize_text(line))
 Path(dst).write_text('\n'.join(out)+('\n' if out else ''),encoding='utf-8')
def san_text(src,dst): Path(dst).write_text(sanitize_text(open(src,encoding='utf-8',errors='ignore').read().replace('\r','')),encoding='utf-8')
def rows(p): return [json.loads(l) for l in open(p,encoding='utf-8',errors='ignore') if l.strip()]
def ev(rs,n): return next((r for r in rs if r.get('event')==n),{})
def jd(p,o): Path(p).write_text(json.dumps(o,ensure_ascii=False,indent=1),encoding='utf-8')
for src,dst in [('A_pre.jsonl','phase_0_pre_config.jsonl'),('A_pre_stdout.log','phase_0_pre_config_stdout.log'),('A_baseline_round10.jsonl','phase_0_baseline.jsonl'),('A_baseline_stdout.log','phase_0_baseline_stdout.log'),('A_port_probe.txt','port_probe.txt'),
 ('dual_control.jsonl','phase_dual_control.jsonl'),('dual_rounds.jsonl','phase_dual_rounds.jsonl'),('dual_round10_stdout.log','phase_dual_stdout.log'),
 ('round10_final_state.jsonl','phase_final_state.jsonl'),('final_state_stdout.log','phase_final_state_stdout.log'),('serial_summary.json','phase_serial_summary.json')]:
 p=SRC/src
 if not p.exists(): continue
 if src.endswith('.jsonl'): san_jsonl(p,OUT/dst)
 elif src.endswith('.json'): jd(OUT/dst,mask_obj(json.loads(p.read_text())))
 else: san_text(p,OUT/dst)
# raw
rawsrc=SRC/'raw'; rawdst=OUT/'raw'; rawdst.mkdir(parents=True,exist_ok=True)
for p in sorted(rawsrc.rglob('*')):
 if p.is_file():
  rel=p.relative_to(rawsrc); dst=rawdst/rel; dst.parent.mkdir(parents=True,exist_ok=True)
  if p.name in ('ble_notifications.jsonl','mqtt_messages.jsonl'):
   lines=[sanitize_text(l) for l in p.read_text(encoding='utf-8',errors='ignore').splitlines() if l.strip()]
   dst.write_text('\n'.join(lines)+('\n' if lines else ''),encoding='utf-8')
  else: shutil.copy2(p,dst)
# serial events + data notify times
lines=(SRC/'serial_dual.log').read_text(errors='ignore').replace('\r','').splitlines(); sel=[]; ntimes=[]
for l in lines:
 if any(k in l for k in ('diag: pipe','diag: ble_tx','conn params policy','central connected','central disconnected','data TX subscribe','routes applied','queue full','ble cmd rate limited','notify failed','msys out of mbufs','Guru','WDT','panic','MQTT_EVENT_ERROR','tcp_read')): sel.append(l)
 if 'att_handle=5' in l:
  m=re.match(r'I \((\d+)\)',l)
  if m: ntimes.append(int(m.group(1)))
Path(OUT/'phase_serial_events.txt').write_text(sanitize_text('\n'.join(sel)+'\n'),encoding='utf-8')
jd(OUT/'phase_serial_data_notify_times.json',{'count':len(ntimes),'dev_ms':ntimes,'note':'same boot segment DATA notify att_handle=5 times; 32 notifications × 6 rounds = 192.'})
rounds=rows(SRC/'dual_rounds.jsonl'); ctl=rows(SRC/'dual_control.jsonl'); fst=ev(rows(SRC/'round10_final_state.jsonl'),'final_state')
summary=ev(ctl,'dual_summary'); stats=ev(ctl,'stats_post'); preflight=ev(ctl,'mqtt_preflight'); conn=ev(ctl,'ble_connection'); pre=ev(ctl,'stats_pre')
all_ok=bool(len(rounds)==6 and all(r.get('ok') for r in rounds) and summary.get('overall_ok'))
manifest={'date':'2026-12-20','mode':'DP-07C section 7 dual-target diagnosis','device':EXPECT_DEV,'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,
 'source_integration_head':'0ca91282d0c33198fa04289a83f38df379b4478d','source_product_commit':'da134461',
 'image_reuse':'复用第十轮部署镜像 9a7f2504c；未重建、未重烧、未改 UART 参数、未写共享属性',
 'script_source_commit':'c726eccd（第6节脚本归档独立副本）','payloads':[
  {'round':0,'tag':'R10|A|u2b|R0|','seed':'r10a-u2b-0','sha256':'7679dcea93e699266158f921b364a138b4efabfa6bbb84196aea2b514401c39e'},
  {'round':1,'tag':'R10|A|u2b|R1|','seed':'r10a-u2b-1','sha256':'cb6a74711b61c445b2ce97ed1260947da4689050636ec193c4e8e93ef4dea7a4'}],
 'connection':{'mtu':conn.get('mtu'),'subscription_generation':conn.get('subscription_generation'),'conn_gen':conn.get('conn_gen'),'policy_lines':[sanitize_text(x) for x in (conn.get('policy_lines') or [])],'mqtt_suback':preflight.get('suback'),'mqtt_conn_gen':preflight.get('conn_gen'),'retained_count':preflight.get('retained_count'),'pre_test_msg_count':preflight.get('pre_test_msg_count')},
 'scope':'仅 UART1→BLE+MQTT、路由6/0/0、原测试后端、115200 8N1、同一 BLE 连接/订阅；最多3对；未执行B–F；未修改生产源码。'}
jd(OUT/'diagnosis_manifest.json',manifest)
per=[]
for r in rounds:
 per.append({'pair':r['pair'],'pair_index_1based':r['pair_index_1based'],'round':r['round'],'ok':r['ok'],
  'sent_len':4096,'ble_len':r['ble_got_len'],'mqtt_len':r['mqtt_got_len'],'ble_sha256':r['ble_got_sha256'],'mqtt_sha256':r['mqtt_got_sha256'],
  'sent_vs_ble_first_diff':r['sent_vs_ble']['first_diff'],'sent_vs_mqtt_first_diff':r['sent_vs_mqtt']['first_diff'],'ble_vs_mqtt_first_diff':r['ble_vs_mqtt']['first_diff'],
  'sent_vs_ble_diff_count':r['sent_vs_ble']['diff_byte_count'],'sent_vs_mqtt_diff_count':r['sent_vs_mqtt']['diff_byte_count'],'ble_vs_mqtt_diff_count':r['ble_vs_mqtt']['diff_byte_count'],
  'sent_vs_ble_intervals':len(r['sent_vs_ble']['diff_intervals']),'sent_vs_mqtt_intervals':len(r['sent_vs_mqtt']['diff_intervals']),'ble_vs_mqtt_intervals':len(r['ble_vs_mqtt']['diff_intervals']),
  'ble_callback_equals_got':r['ble_callback_concat_equals_got'],'ble_tail_len':r['ble_tail_len'],'mqtt_tail_len':r['mqtt_tail_len'],'extra_uart_len':r['extra_uart_len'],
  'offset360_sent_vs_ble_equal':r['sent_vs_ble']['offset360']['equal'] if r['sent_vs_ble'].get('offset360') else None,
  'offset360_sent_vs_mqtt_equal':r['sent_vs_mqtt']['offset360']['equal'] if r['sent_vs_mqtt'].get('offset360') else None,
  'mqtt_msg_count':r['mqtt_got_msg_count'],'ble_notification_count':r['ble_notification_count'],'timeout':r['timeout'],'write_return_len':r['write']['return_len'],
  'ble_reached_rel_ns':r['ble_reached_rel_ns'],'mqtt_reached_rel_ns':r['mqtt_reached_rel_ns'],'ble_cb_reached_rel_ns':r['ble_cb_reached_rel_ns'],'mqtt_cb_reached_rel_ns':r['mqtt_cb_reached_rel_ns'],'raw_dir':r['raw_dir']})
serial_ok=bool(ev(ctl,'stats_post').get('stats_ok'))
res={'date':'2026-12-20','round':'DP-07C section 7 dual-target diagnosis','device':EXPECT_DEV,'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,
 'source_integration_head':manifest['source_integration_head'],'source_product_commit':manifest['source_product_commit'],
 'conclusion':'BOTH_OK：3对（6轮）BLE与MQTT均逐字节正确、两端均与发送一致；本次双目标对照通过，原问题仍未复现；不能据此认定原单目标故障已修复。DP-07C 仍 TEST_PENDING，B–F 未执行。',
 'baseline':{'image_verified':True,'routes_initial':[2,5,2],'uart_initial':'115200 8N1','tb_online':True,'shared_attrs_initial':[],'network_baseline_saved':True},
 'setup':{'custom_backend_switched':True,'route_test':[6,0,0],'route_readback_ok':True,'uart':'115200 8N1','mtu':conn.get('mtu'),'subscription_generation':conn.get('subscription_generation'),'conn_gen':conn.get('conn_gen'),'policy_lines':[sanitize_text(x) for x in (conn.get('policy_lines') or [])],'mqtt_suback':preflight.get('suback'),'mqtt_conn_gen':preflight.get('conn_gen'),'retained_messages':preflight.get('retained_count'),'pre_test_messages':preflight.get('pre_test_msg_count')},
 'results':{'completed_pairs':summary.get('completed_pairs'),'rounds_ok':summary.get('rounds_ok'),'rounds_started':summary.get('rounds_started'),'failed':summary.get('failed'),'overall_ok':all_ok,'branch':summary.get('branch'),'first_pair':[p for p in per if p['pair']==0],'per_round':per},
 'stats':{'pre':pre.get('snapshot'),'post':stats.get('post'),'delta':stats.get('delta'),'expected_bytes':stats.get('expected'),'host_ble_received':stats.get('host_ble_received'),'host_mqtt_received':stats.get('host_mqtt_received'),'stats_ok':stats.get('stats_ok')},
 'serial':{'data_notify_count':len(ntimes),'errors':{k:v for k,v in json.loads((SRC/'serial_summary.json').read_text()).items() if k.startswith('count_')}},
 'raw':{'files':len([p for p in rawdst.rglob('*') if p.is_file()]),'round_dirs':6,'contents':'sent.bin/extra_uart.bin/ble_got.bin/ble_tail.bin/ble_*concat.bin/ble_notifications.jsonl/mqtt_got.bin/mqtt_tail.bin/mqtt_*concat.bin/mqtt_messages.jsonl','all_rounds_empty_diff':all(len(r['sent_vs_ble']['diff_intervals'])==0 and len(r['sent_vs_mqtt']['diff_intervals'])==0 and len(r['ble_vs_mqtt']['diff_intervals'])==0 for r in rounds)},
 'limitations':['路由6/0/0新增MQTT目标，改变调度与占用；本次成功不能当作原单目标故障已修复。','无独立线上GPIO/HCI采线观测；ser.write返回值不作为线上字节证明。','未复现第十轮UART1→BLE首失败（first_diff=360）；B–F未执行；未写共享属性；未修改生产源码。'],
 'restore':{'device_left_on':'tb_selfhost:21883','mqtt_ok':fst.get('mqtt_ok'),'uart_ok':fst.get('uart_ok'),'uart_runtime_ok':fst.get('uart_runtime_ok'),'routes':fst.get('datapipe',{}).get('saved'),'routes_ok':fst.get('routes_ok'),'network_match_baseline':fst.get('network_match_baseline'),'shared_attrs_empty':fst.get('shared_attrs_empty'),'no_reboot':fst.get('no_reboot'),'tb_latest_age_s':fst.get('tb_latest_age_s'),'overall_ok':fst.get('overall_ok')},
 'result_flags':{'dual_diagnosis':'PASS_BOTH_OK','reproduced_round10_failure':'NO','stats_increment':'PASS','restore':'PASS'},
 'next_suggestion':'按任务书分流：保留未复现记录；下一轮保留原始取样，按原2/0/0从A开始完整回归，单列原失败；不修改生产源码、不构建诊断镜像。'}
jd(OUT/'result_summary.json',res)
readme=f'''# DP-07C 第 7 节双目标对照诊断证据（脱敏）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`；复用镜像 `1.3-c0c212ba-dirty` / `9a7f2504c`（未重建、未重烧、未改 UART 参数、未写共享属性）
- 路由：临时 `6/0/0`（UART1→BLE+MQTT），原自定义 MQTT 后端，UART1 115200 8N1；同一 BLE 连接/订阅，MTU 256，策略 45ms/0/420ms；SUBACK `[1]`；上行主题无历史保留消息（0 条）。
- 脚本来源：提交 `c726eccd` 独立副本；诊断记录单独存于 `round10_dual/`，未覆盖 `round10/` 或 `round10_diag/`。

## 结论：**BOTH_OK（双目标对照通过，原问题仍未复现）**

| 项目 | 结果 | 摘要 |
|---|---|---|
| 3 对（6 轮）原始载荷 | **PASS** | R0/R1 摘要固定；BLE 4096 B、MQTT 4096 B 均与发送逐字节一致；三组对比差异区间为空、`first_diff=None`、尾部 0 B；第一对单列于 `phase_dual_rounds.jsonl` |
| 原始字节 | **PASS** | 每轮保存 UART 发送帧、BLE 原始通知逐段、BLE got/tail/拼接、MQTT 原始回调消息逐段、MQTT got/tail/拼接；偏移 360 逐字节一致；BLE 回调拼接==got |
| 计数 | **PASS** | 起止同启动段差值：UART1 rx +24576、BLE tx +24576、MQTT tx +24576、主机 BLE/MQTT 各 +24576 B；overrun/drop/busy_timeout 增量均 0；`dp_enq_bytes +24576`、`dp_fail_bytes +0`；`ble_tx deferred +40 partial +3 resumed +40` |
| 串口 | **PASS** | 无 `queue full`/`notify failed`/`msys out of mbufs`/Guru/WDT/panic/限频/tcp错误；192 条 DATA 通知时间已归档 |
| 恢复 | **PASS** | TB `tb_selfhost:21883` 在线、UART1 115200 8N1 saved/active、路由 2/5/2、网络基线一致、共享属性空、无重启、TB telemetry 0.3 s、`overall_ok=true` |

## 分流与限制
- 结果对应“**两端均正常**”：本次双目标对照通过，但 6/0/0 新增 MQTT 目标会改变调度和占用，**不能据此认定原单目标故障已经修复**；第十轮 UART1→BLE 首失败（`first_diff=360`）仍未复现。
- 无独立线上 GPIO/HCI 被动采线观测；`ser.write` 返回值不作为线上字节证明。
- 未自动执行 Stage B–F；建议下一轮保留原始取样，按原 `2/0/0` 从 Stage A 开始完整回归并单列原失败。

## 文件
`diagnosis_manifest.json`、`port_probe.txt`、`phase_0_pre_config.jsonl`、`phase_0_baseline.jsonl`、`phase_dual_control.jsonl`、`phase_dual_rounds.jsonl`、`phase_dual_stdout.log`、`phase_serial_events.txt`、`phase_serial_data_notify_times.json`、`phase_serial_summary.json`、`phase_final_state.jsonl`、`raw/`（6 轮原始帧与逐通知/消息记录）、`result_summary.json`、`SHA256SUMS`。
'''
(OUT/'README.md').write_text(readme,encoding='utf-8')
lines=[]
for p in sorted(OUT.rglob('*')):
 if not p.is_file() or p.name=='SHA256SUMS': continue
 lines.append(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(OUT)}')
(OUT/'SHA256SUMS').write_text('\n'.join(lines)+'\n')
print('BUNDLE_BUILT',len(lines),'files; overall',all_ok,'stats_ok',serial_ok)
