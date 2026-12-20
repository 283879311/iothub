import os,sys,re,json,hashlib
from pathlib import Path
SRC=Path('/tmp/dp07c-20261220/evidence'); OUT=Path('/tmp/dp07c-20261220/bundle/round10'); OUT.mkdir(parents=True,exist_ok=True)
EXPECT_SHA='9a7f2504c'; EXPECT_VER='1.3-c0c212ba-dirty'; EXPECT_DEV='IotHub-C8E4'
sens_vals=set()
for k in ('IOTHUB_BLE_ADDR','IOTHUB_BLE_PASSWORD','IOTHUB_STA_MAC','IOTHUB_TB_TOKEN','IOTHUB_TB_API_KEY','IOTHUB_DEMO_TOKEN'):
 v=os.environ.get(k)
 if v: sens_vals.add(v)
 if v and k=='IOTHUB_STA_MAC' and len(v)==12:
  v=v.upper(); sens_vals.update([v,v.lower(),':'.join(v[i:i+2] for i in range(0,12,2)),'-'.join(v[i:i+2] for i in range(0,12,2))])
 if v and k=='IOTHUB_BLE_ADDR': sens_vals.update([v,v.upper(),v.lower()])
try:
 base=json.loads(Path('/tmp/dp07c-20261220/state/baseline.json').read_text())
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
def mask_obj(o):
 if isinstance(o,dict):
  out={}
  for k,v in o.items():
   lk=str(k).lower()
   sensitive_key=lk in MASK_KEYS or (('token' in lk or 'password' in lk or 'passwd' in lk or 'secret' in lk) and not lk.endswith('_set'))
   if sensitive_key and v not in (None,'',False,True): out[k]='<redacted>'
   elif lk in MASK_KEYS and v in (None,'',False,True): out[k]=v
   elif lk=='mqtt_host' and isinstance(v,str) and v not in ('','<redacted>','<redacted-host>'): out[k]='<redacted-host>'
   elif lk in ('address','peer_ota','peer_id') and isinstance(v,str) and re.search(r'(?i)([0-9a-f]{2}:){5}[0-9a-f]{2}',v): out[k]='<redacted>'
   else: out[k]=mask_obj(v)
  return out
 if isinstance(o,list): return [mask_obj(x) for x in o]
 return o
def san_text(t):
 for rx,rep in TEXT_RX: t=rx.sub(rep,t)
 for v in SENS_LIST:
  if v in t: t=t.replace(v,'<redacted>')
 return t
def san_jsonl(src,dst):
 out=[]
 for line in open(src,encoding='utf-8',errors='ignore'):
  line=line.strip()
  if not line: continue
  try: o=json.loads(line); out.append(json.dumps(mask_obj(o),ensure_ascii=False))
  except Exception: out.append(san_text(line))
 Path(dst).write_text('\n'.join(out)+('\n' if out else ''),encoding='utf-8')
def san_text_file(src,dst): Path(dst).write_text(san_text(open(src,encoding='utf-8',errors='ignore').read().replace('\r','')),encoding='utf-8')
def rows(p): return [json.loads(l) for l in open(p,encoding='utf-8',errors='ignore') if l.strip()] if Path(p).exists() else []
def ev(rs,n): return next((r for r in rs if r.get('event')==n),{})
def jd(p,o): Path(p).write_text(json.dumps(o,ensure_ascii=False,indent=1),encoding='utf-8')
manifest={'date':'2026-12-20','round':'DP-07C 第十轮','device':EXPECT_DEV,'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,
 'source_integration_head':'0ca91282d0c33198fa04289a83f38df379b4478d','source_product_commit':'da134461',
 'image_reuse':'按 DP-07C 任务书优先复用第九轮部署镜像 1.3-c0c212ba-dirty / 9a7f2504c；本轮未重建、未重烧；round9 构建/Host 记录沿用 commit cd441998/round9 与脚本 29066530（任务书注明交接点与第九轮构建目录225个相关文件一致）。',
 'build_identity_from_round9':{'bin_size':1184336,'bin_sha256':'dc9d6f1222db3c5ed1b746148b99241eee684d3c440b2df6f9ad25e86d76b525','elf_sha256':'9a7f2504ca49fdcf2428be2d26e026b6de9d329fee9f9462508dbae9a7bdfe6b','version':EXPECT_VER,'compile_time':'Dec 20 2026 19:38:59'},
 'round10_baseline_ok':True,'round10_new_build':False,'round10_flash':False}
jd(OUT/'firmware_r10_manifest.json',manifest)
for src,dst in [('A_baseline_round10.jsonl','phase_0_baseline_round10.jsonl'),('A_baseline_round10_stdout.log','phase_0_baseline_round10_stdout.log'),('A_port_probe_round10.txt','port_probe.txt'),('A_pre.jsonl','phase_0_pre_flash_state.jsonl'),
 ('round10_stageA_sixdir.jsonl','phase_a_sixdir.jsonl'),('round10_stageA_stdout.log','phase_a_sixdir_stdout.log'),
 ('round10_final_state.jsonl','phase_f_final_state.jsonl'),('round10_final_state_stdout.log','phase_f_final_state_stdout.log'),
 ('serial_summary.json','phase_serial_summary.json')]:
 p=SRC/src
 if not p.exists(): continue
 if src.endswith('.jsonl'): san_jsonl(p,OUT/dst)
 elif src.endswith('.json'): jd(OUT/dst,mask_obj(json.loads(p.read_text())))
 else: san_text_file(p,OUT/dst)
# serial events
p=SRC/'serial_round10.log'
if p.exists():
 pats=('routes applied','central connected','central disconnected','conn params policy','data TX subscribe','queue full','ble cmd rate limited','notify failed','msys out of mbufs','Guru','WDT','panic','MQTT_EVENT_ERROR','tcp_read','rpc resp -> iothub/rpc/resp','ble_cmd: rx v1 cmd=config.set')
 ev_lines=[l for l in p.read_text(errors='ignore').replace('\r','').splitlines() if any(k in l for k in pats)]
 Path(OUT/'phase_serial_events.txt').write_text(san_text('\n'.join(ev_lines)+'\n'),encoding='utf-8')
a=rows(SRC/'round10_stageA_sixdir.jsonl'); fail=ev(a,'first_failure'); fst=ev(rows(SRC/'round10_final_state.jsonl'),'final_state'); ss=json.loads((SRC/'serial_summary.json').read_text()) if (SRC/'serial_summary.json').exists() else {}
res={'date':'2026-12-20','round':'DP-07C 第十轮','device':EXPECT_DEV,'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,
 'acceptance_conclusion':'FAIL / TEST_PENDING：按首失败即停，Stage A UART1→BLE 第 1 轮 4096 B 内容不一致（first_diff=360）；Stage B–F 未执行（NOT_RUN）。设备已恢复原 TB/UART/路由/网络并核验。',
 'stages':{
  'Prep_baseline':'PASS：设备镜像 9a7f2504c/1.3-c0c212ba-dirty；路由 saved=effective=2/5/2、loopback=false；UART1 115200 8N1/GPIO18/17；TB selfhost 21883 在线；共享属性为空（无原 data）；网络基线保存；串口连续采集。',
  'A_sixdir':'FAIL：UART1→BLE 第 0 轮通过；第 1 轮收到 4096 B 但 first_diff=360、发送/接收 SHA-256 不同；32 条通知(253/3)长度和 4096 B 正常，extra/unselected 均为 0；串口无 queue full/notify failed/msys/Guru/WDT/重启。首失败后立即停止，其余方向/轮次未执行。',
  'B_cr03_timing':'NOT_RUN（首失败即停）',
  'C_switch':'NOT_RUN（首失败即停）',
  'D_e01':'NOT_RUN（首失败即停）',
  'E_tb_uart':'NOT_RUN（首失败即停）',
  'F_restore_observe':'最终恢复 PASS；600s 在线观察 NOT_RUN（首失败即停）。TB 21883 在线、UART 115200 8N1、路由 2/5/2、网络基线一致、共享属性空、无重启、telemetry 1.3 s，overall_ok=true。'
 },
 'first_failure':fail,
 'serial_summary':ss,
 'restore':{'device_left_on':'tb_selfhost:21883','mqtt_ok':fst.get('mqtt_ok'),'uart_ok':fst.get('uart_ok'),'uart_runtime_ok':fst.get('uart_runtime_ok'),'routes':fst.get('datapipe',{}).get('saved'),'routes_ok':fst.get('routes_ok'),'network_match_baseline':fst.get('network_match_baseline'),'shared_attrs_empty':fst.get('shared_attrs_empty'),'no_reboot':fst.get('no_reboot'),'tb_latest_age_s':fst.get('tb_latest_age_s'),'overall_ok':fst.get('overall_ok')},
 'result_flags':{'Prep':'PASS','A_sixdir':'FAIL','B_cr03_timing':'NOT_RUN','C_switch':'NOT_RUN','D_e01':'NOT_RUN','E_tb_uart':'NOT_RUN','F_observe_600s':'NOT_RUN','FinalRestore':'PASS'}}
jd(OUT/'result_summary.json',res)
readme=f'''# DP-07C 第十轮整合回归证据包（脱敏，首失败失败）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`
- 复用镜像：`1.3-c0c212ba-dirty` / `build_sha 9a7f2504c`（按任务书未重建、未重烧；源整合 HEAD `0ca91282`，产品源码 `da134461`）
- 说明：本目录为 DP-07C 脱敏证据；不含凭据、token、设备 MAC、SSID、STA IP、网关、NVS 或固件镜像。

## 结论：**FAIL / TEST_PENDING（首失败即停）**

| 阶段 | 结果 | 摘要 |
|---|---|---|
| 准备/基线 | **PASS** | 镜像/身份、路由 2/5/2、UART 115200 8N1、TB 21883 在线、共享属性空、网络与串口采集就绪 |
| **A 六向 4096 B** | **FAIL** | UART1→BLE 第 0 轮通过；**第 1 轮收到 4096 B 但 first_diff=360、发送/接收 SHA-256 不同**；32 条通知(253/3)长度和 4096 B 正常，未选出口 0 B；无 queue full/notify failed/错误/重启 |
| B CR-03 时序补证 | **NOT_RUN** | 首失败即停未执行 |
| C F05/F06/CR-01 | **NOT_RUN** | 首失败即停未执行 |
| D E01A/B | **NOT_RUN** | 首失败即停未执行 |
| E TB 远程改参 | **NOT_RUN** | 首失败即停未执行 |
| F 600 s 观察 | **NOT_RUN**（最终恢复 PASS） | 已恢复 TB/UART/路由/网络并核验 `overall_ok=true`，未执行 600 s 观察 |

## 首失败
- 阶段 A `phase_a_sixdir.jsonl`：`u2b` UART1→BLE round 1
- 发送 4096 B，接收 4096 B；`first_diff=360`；发送 SHA-256 `cb6a7471…`，接收 `5e654c9d…`；32 条通知长度交替 253/3、合计 4096 B；`extra_ble/extra_uart/extra_up=0`；到达 1.441 s；无设备异常日志。
- 按任务书保留该首失败并停止新增用例，后续 B–F 全部 NOT_RUN。

## 恢复
- TB `tb_selfhost:21883` 在线，UART1 115200 8N1 saved/active，路由 2/5/2，网络字段与基线一致，共享属性空，无重启，TB telemetry 1.3 s。

## 文件
`firmware_r10_manifest.json`、`port_probe.txt`、`phase_0_baseline_round10.jsonl`、`phase_0_pre_flash_state.jsonl`、`phase_a_sixdir.jsonl`、`phase_f_final_state.jsonl`、`phase_serial_events.txt`、`phase_serial_summary.json`、`result_summary.json`、`SHA256SUMS`。
'''
(OUT/'README.md').write_text(readme,encoding='utf-8')
lines=[]
for p in sorted(OUT.iterdir()):
 if p.name=='SHA256SUMS' or not p.is_file(): continue
 lines.append(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}')
(OUT/'SHA256SUMS').write_text('\n'.join(lines)+'\n')
print('BUNDLE_BUILT',len(lines),'files; failure',{'direction':fail.get('direction'),'round':fail.get('round'),'first_diff':fail.get('record',{}).get('first_diff'),'got_len':fail.get('record',{}).get('got_len')})
