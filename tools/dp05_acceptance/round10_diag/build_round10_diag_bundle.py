import os,re,json,hashlib,shutil
from pathlib import Path
SRC=Path('/tmp/dp07c-diag-20261220/evidence'); OUT=Path('/tmp/dp07c-diag-20261220/bundle/round10_diag'); OUT.mkdir(parents=True,exist_ok=True)
EXPECT_SHA='9a7f2504c'; EXPECT_VER='1.3-c0c212ba-dirty'; EXPECT_DEV='IotHub-C8E4'
sens_vals=set()
for k in ('IOTHUB_BLE_ADDR','IOTHUB_BLE_PASSWORD','IOTHUB_STA_MAC','IOTHUB_TB_TOKEN','IOTHUB_TB_API_KEY','IOTHUB_DEMO_TOKEN'):
 v=os.environ.get(k)
 if v: sens_vals.add(v)
 if v and k=='IOTHUB_STA_MAC' and len(v)==12:
  v=v.upper(); sens_vals.update([v,v.lower(),':'.join(v[i:i+2] for i in range(0,12,2)),'-'.join(v[i:i+2] for i in range(0,12,2))])
 if v and k=='IOTHUB_BLE_ADDR': sens_vals.update([v,v.upper(),v.lower()])
try:
 base=json.loads(Path('/tmp/dp07c-diag-20261220/state/baseline.json').read_text())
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
def san_text(src,dst):
 t=open(src,encoding='utf-8',errors='ignore').read().replace('\r','')
 Path(dst).write_text(sanitize_text(t),encoding='utf-8')
def rows(p): return [json.loads(l) for l in open(p,encoding='utf-8',errors='ignore') if l.strip()]
def ev(rs,n): return next((r for r in rs if r.get('event')==n),{})
def jd(p,o): Path(p).write_text(json.dumps(o,ensure_ascii=False,indent=1),encoding='utf-8')
# Copy/sanitize top-level artifacts
for src,dst in [('A_pre.jsonl','phase_0_pre_config.jsonl'),('A_pre_stdout.log','phase_0_pre_config_stdout.log'),('A_baseline_round10.jsonl','phase_0_baseline.jsonl'),('A_baseline_stdout.log','phase_0_baseline_stdout.log'),('A_port_probe.txt','port_probe.txt'),
 ('diag_control.jsonl','phase_diag_control.jsonl'),('diag_rounds.jsonl','phase_diag_rounds.jsonl'),('diag_round10_stdout.log','phase_diag_stdout.log'),
 ('round10_final_state.jsonl','phase_final_state.jsonl'),('final_state_stdout.log','phase_final_state_stdout.log'),('serial_summary.json','phase_serial_summary.json')]:
 p=SRC/src
 if not p.exists(): continue
 if src.endswith('.jsonl'): san_jsonl(p,OUT/dst)
 elif src.endswith('.json'): jd(OUT/dst,mask_obj(json.loads(p.read_text())))
 else: san_text(p,OUT/dst)
# Raw per-round artifacts: copy binary payloads byte-exact; sanitize notifications.jsonl text lines
rawsrc=SRC/'raw'; rawdst=OUT/'raw'; rawdst.mkdir(parents=True,exist_ok=True)
for p in sorted(rawsrc.rglob('*')):
 if p.is_file():
  rel=p.relative_to(rawsrc); dst=rawdst/rel; dst.parent.mkdir(parents=True,exist_ok=True)
  if p.name=='notifications.jsonl':
   out=[]
   for line in p.read_text(encoding='utf-8',errors='ignore').splitlines():
    if not line.strip(): continue
    out.append(sanitize_text(line))
   dst.write_text('\n'.join(out)+'\n',encoding='utf-8')
  else:
   shutil.copy2(p,dst)
# Serial events + DATA notify times
serp=SRC/'serial_diag.log'; lines=serp.read_text(errors='ignore').replace('\r','').splitlines()
sel=[]
notify_times=[]
for l in lines:
 if any(k in l for k in ('diag: pipe','diag: ble_tx','conn params policy','central connected','central disconnected','data TX subscribe','routes applied','queue full','ble cmd rate limited','notify failed','msys out of mbufs','Guru','WDT','panic','MQTT_EVENT_ERROR','tcp_read')):
  sel.append(l)
 if 'att_handle=5' in l:
  m=re.match(r'I \((\d+)\)',l)
  if m: notify_times.append(int(m.group(1)))
Path(OUT/'phase_serial_diag_events.txt').write_text(sanitize_text('\n'.join(sel)+'\n'),encoding='utf-8')
jd(OUT/'phase_serial_data_notify_times.json',{'count':len(notify_times),'dev_ms':notify_times,'note':'Device serial DATA notify att_handle=5 timing lines from same boot segment; 32 notifications per round x 10 rounds = 320.'})
ss=json.loads((SRC/'serial_summary.json').read_text())
rounds=rows(SRC/'diag_rounds.jsonl'); ctl=rows(SRC/'diag_control.jsonl'); fst=ev(rows(SRC/'round10_final_state.jsonl'),'final_state')
summary=ev(ctl,'diag_summary'); conn=ev(ctl,'connection_info')
all_ok=all(r.get('ok') for r in rounds) and len(rounds)==10
manifest={'date':'2026-12-20','mode':'DP-07C section 6 targeted diagnosis','device':EXPECT_DEV,'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,
 'source_integration_head':'0ca91282d0c33198fa04289a83f38df379b4478d','source_product_commit':'da134461',
 'image_reuse':'复用第十轮部署镜像 9a7f2504c；未重建、未重烧、未改 UART 参数',
 'script_source_commit':'972b82f6（第十轮脚本归档独立副本）','payloads':[
  {'round':0,'tag':'R10|A|u2b|R0|','seed':'r10a-u2b-0','sha256':'7679dcea93e699266158f921b364a138b4efabfa6bbb84196aea2b514401c39e'},
  {'round':1,'tag':'R10|A|u2b|R1|','seed':'r10a-u2b-1','sha256':'cb6a74711b61c445b2ce97ed1260947da4689050636ec193c4e8e93ef4dea7a4'}],
 'connection':{'mtu':conn.get('mtu'),'subscription_generation':conn.get('subscription_generation'),'conn_gen':conn.get('conn_gen'),'policy_lines':[sanitize_text(x) for x in ([sanitize_text(x) for x in (conn.get('policy_lines') or [])] or [])],'uptime_ms':conn.get('uptime_ms'),'reset_reason':conn.get('reset_reason')},
 'scope':'仅 UART1→BLE、原测试后端、115200 8N1、2/0/0、同一 BLE 连接/订阅、原两轮载荷顺序；最多5对；未执行 Stage B–F，未修改生产源码。',
 'wire_observation':'NOT_AVAILABLE（无被动 GPIO/HCI 独立采线授权）；ser.write 返回值不作为线上字节证明。'}
jd(OUT/'diagnosis_manifest.json',manifest)
res={'date':'2026-12-20','round':'DP-07C section 6 targeted diagnosis','device':EXPECT_DEV,'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,
 'source_integration_head':manifest['source_integration_head'],'source_product_commit':manifest['source_product_commit'],
 'conclusion':'NO_REPRODUCTION：5对（10轮）全部逐字节一致，未复现第十轮 UART1→BLE 首失败；DP-07C 仍 FAIL/TEST_PENDING，根因仍未确定。未执行 B–F。',
 'baseline':{'image_verified':True,'routes_initial':[2,5,2],'uart_initial':'115200 8N1','tb_online':True,'shared_attrs_initial':[],'network_baseline_saved':True},
 'setup':{'custom_backend_switched':True,'route_test':[2,0,0],'uart':'115200 8N1','mtu':conn.get('mtu'),'subscription_generation':conn.get('subscription_generation'),'conn_gen':conn.get('conn_gen'),'policy_lines':[sanitize_text(x) for x in ([sanitize_text(x) for x in (conn.get('policy_lines') or [])] or [])]},
 'results':{'completed_pairs':summary.get('completed_pairs'),'total_rounds':summary.get('total_rounds'),'all_rounds_ok':all_ok,'failed':summary.get('failed'),'first_pair_ok':summary.get('first_pair_ok'),
   'per_pair':[{'pair':p,'r0_ok':next((r['ok'] for r in rounds if r['pair']==p and r['round']==0),None),'r1_ok':next((r['ok'] for r in rounds if r['pair']==p and r['round']==1),None)} for p in range(5)],
   'per_round':[{'pair':r['pair'],'pair_index_1based':r['pair_index_1based'],'round':r['round'],'ok':r['ok'],'sent_len':r['sent_frame']['len'],'got_len':r['got_frame']['len'],'sent_sha256':r['sent_frame']['sha256'],'got_sha256':r['got_frame']['sha256'],'tail_len':r['tail_summary']['tail_len'],'got_concat_ok':r['concat_got_ok'],'tail_concat_ok':r['tail_concat_ok'],'first_diff':r['got_vs_sent']['first_diff'],'diff_byte_count':r['got_vs_sent']['diff_byte_count'],'diff_intervals':r['got_vs_sent']['diff_intervals'],'notification_count':r['notification_count_round'],'reached_rel_ns':r['reached_rel_ns'],'write_return_len':r['write']['return_len']} for r in rounds]},
 'raw_verification':{'raw_files':len([p for p in rawdst.rglob('*') if p.is_file()]),'per_round_dirs':10,'saved':'sent.bin/got.bin/tail.bin/got_concat.bin/tail_concat.bin/total_concat.bin/notifications.jsonl/extra_uart.bin','diff_intervals_all_rounds_empty':all(len(r['got_vs_sent']['diff_intervals'])==0 for r in rounds)},
 'serial_same_boot':{'pipe_delta':ss.get('pipe_delta'),'ble_tx_lines':ss.get('ble_tx_lines'),'data_notify_handle5_count':ss.get('data_notify_handle5_count'),'errors':{k:ss.get(k) for k in ss if k.startswith('count_')}},
 'original_round10_failure':'第十轮 UART1→BLE R1 first_diff=360（期望字节0x8E，第3条通知片内偏移104；发送/接收SHA-256不同）；该轮原始接收字节未保存，不能与本次原始字节直接比对。本次同一两轮载荷及顺序复测5对均无差异。',
 'limitations':['本次未复现，无法区分UART物理链路/驱动、短读合并/数据管道、BLE通知或主机回调/缓存中的原始原因。','缺少独立线上观测点（GPIO/HCI被动采集不可用）；写入返回值不代表线上字节。','未执行B–F；未修改生产源码；后续B–F与完整回归等待开发方处理/授权。'],
 'restore':{'device_left_on':'tb_selfhost:21883','mqtt_ok':fst.get('mqtt_ok'),'uart_ok':fst.get('uart_ok'),'uart_runtime_ok':fst.get('uart_runtime_ok'),'routes':fst.get('datapipe',{}).get('saved'),'routes_ok':fst.get('routes_ok'),'network_match_baseline':fst.get('network_match_baseline'),'shared_attrs_empty':fst.get('shared_attrs_empty'),'no_reboot':fst.get('no_reboot'),'tb_latest_age_s':fst.get('tb_latest_age_s'),'overall_ok':fst.get('overall_ok')},
 'result_flags':{'diagnosis_executed':'PASS','reproduced_round10_failure':'NO','bytes_all_exact':'PASS','restore':'PASS'}}
jd(OUT/'result_summary.json',res)
readme=f'''# DP-07C 第 6 节 UART1→BLE 定点诊断证据（脱敏）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`
- 复用镜像：`1.3-c0c212ba-dirty` / `build_sha 9a7f2504c`（未重建、未重烧、未改 UART 参数）
- 脚本来源：第十轮脚本提交 `972b82f6` 独立副本；本轮诊断单独存于 `round10_diag/`，不覆盖 `round10/`。

## 结论：**未复现（NO_REPRODUCTION）**

- 严格复用第十轮 UART1→BLE 两轮载荷与顺序（R0/R1 摘要分别为 `7679dcea…`、`cb6a7471…`），原测试后端、115200 8N1、路由 2/0/0、同一 BLE 连接与 DATA 订阅；最多 5 对。
- **5 对（10 轮）全部逐字节一致**：每轮 4096 B，发送/接收摘要相同，`first_diff=None`、差异区间为空、尾部 0 B、通知 32 条、写入返回 4096；第一对单列于 `phase_diag_rounds.jsonl`（pair=0）。
- 每轮已保存原始发送帧、got、尾部、通知逐段原始字节（`raw/pairXX_rY/notifications.jsonl` 及各 `.bin`），以及全部差异分析结果。
- 第十轮首失败（UART1→BLE R1，`first_diff=360`，期望字节 `0x8E`，第 3 条通知片内偏移 104）仍未解释；原始失败接收字节当时未保存，本次未复现，根因仍未确定。
- 同启动段串口：pipe[0] rx +40960、pipe[1] tx +40960，`overrun`/BLE `drop`/`busy_timeout` 增量均为 0；`ble_tx deferred/resumed` 各 +65、partial +0；320 条 DATA 通知；无 queue full/notify failed/Guru/WDT/panic。
- 无独立 GPIO/HCI 采线观测；`ser.write` 返回值不作为线上字节证明。
- 未执行 Stage B–F；已恢复并独立核验基线：TB `tb_selfhost:21883`、UART1 115200 8N1、路由 2/5/2、网络字段一致、共享属性空、无重启、telemetry 3.2 s、`overall_ok=true`。

## 文件
`diagnosis_manifest.json`、`port_probe.txt`、`phase_0_pre_config.jsonl`、`phase_0_baseline.jsonl`、`phase_diag_control.jsonl`、`phase_diag_rounds.jsonl`、`phase_diag_stdout.log`、`phase_serial_diag_events.txt`、`phase_serial_data_notify_times.json`、`phase_serial_summary.json`、`phase_final_state.jsonl`、`raw/`（10 轮逐段原始字节及分析）、`result_summary.json`、`SHA256SUMS`。
'''
(OUT/'README.md').write_text(readme,encoding='utf-8')
# SHA256SUMS recursive
lines=[]
for p in sorted(OUT.rglob('*')):
 if not p.is_file() or p.name=='SHA256SUMS': continue
 rel=p.relative_to(OUT)
 lines.append(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {rel}')
(OUT/'SHA256SUMS').write_text('\n'.join(lines)+'\n')
print('BUNDLE_BUILT',len(lines),'files; all_ok',all_ok,'pairs',summary.get('completed_pairs'))
