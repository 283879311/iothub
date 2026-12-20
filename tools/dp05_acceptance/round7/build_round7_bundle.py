import os, sys, re, json, hashlib
from pathlib import Path
SRC=Path('/tmp/dp07a-20261220/evidence'); OUT=Path('/tmp/dp07a-20261220/bundle/round7')
OUT.mkdir(parents=True, exist_ok=True)
EXPECT_SHA='a34988d29'; EXPECT_VER='1.3-83c1291c-dirty'; EXPECT_DEV='IotHub-C8E4'
sens_vals=set()
for k in ('IOTHUB_BLE_ADDR','IOTHUB_BLE_PASSWORD','IOTHUB_STA_MAC','IOTHUB_TB_TOKEN','IOTHUB_TB_API_KEY','IOTHUB_DEMO_TOKEN'):
 v=os.environ.get(k)
 if v: sens_vals.add(v)
 if v and k=='IOTHUB_STA_MAC' and len(v)==12:
  v=v.upper(); sens_vals.update([v,v.lower(),':'.join(v[i:i+2] for i in range(0,12,2)),'-'.join(v[i:i+2] for i in range(0,12,2))])
 if v and k=='IOTHUB_BLE_ADDR': sens_vals.update([v,v.upper(),v.lower()])
try:
 base=json.loads(Path('/tmp/dp07a-20261220/state/baseline.json').read_text())
 def collect(o):
  if isinstance(o,dict):
   for k,v in o.items():
    lk=str(k).lower()
    if isinstance(v,str) and len(v)>=4 and any(x in lk for x in ('ssid','sta_ip','sta_static','bssid','sta_password','client_id','bt_device_name','secret','mqtt_host','mac','password','token')):
     sens_vals.add(v)
    collect(v)
  elif isinstance(o,list):
   for x in o: collect(x)
 collect(base)
except Exception: base={}
sens_vals={v for v in sens_vals if isinstance(v,str) and len(v)>=4 and v not in (EXPECT_DEV,'IotHub-C8E4')}
SENS_LIST=sorted(sens_vals,key=len,reverse=True)
TEXT_RX=[(re.compile(r'iothub-[0-9A-Fa-f]{12}'),'iothub-<redacted-mac>'),
         (re.compile(r'(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b'),'<redacted-mac>'),
         (re.compile(r'\b192\.168\.\d{1,3}\.\d{1,3}\b'),'<redacted-lan-ip>')]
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
   elif lk=='address' and isinstance(v,str) and re.search(r'(?i)([0-9a-f]{2}:){5}[0-9a-f]{2}',v): out[k]='<redacted>'
   else: out[k]=mask_obj(v)
  return out
 if isinstance(o,list): return [mask_obj(x) for x in o]
 return o
def sanitize_text(t):
 for rx,rep in TEXT_RX: t=rx.sub(rep,t)
 for v in SENS_LIST:
  if v in t: t=t.replace(v,'<redacted>')
 return t
def san_jsonl(src,dst):
 out=[]; n=0
 for line in open(src,encoding='utf-8',errors='ignore'):
  line=line.strip()
  if not line: continue
  try: obj=json.loads(line)
  except Exception: out.append(sanitize_text(line)); n+=1; continue
  out.append(json.dumps(mask_obj(obj),ensure_ascii=False)); n+=1
 Path(dst).write_text('\n'.join(out)+('\n' if out else ''),encoding='utf-8'); return n
def san_text(src,dst):
 t=open(src,encoding='utf-8',errors='ignore').read().replace('\r','')
 Path(dst).write_text(sanitize_text(t),encoding='utf-8')
def san_text_str(t,dst): Path(dst).write_text(sanitize_text(t.replace('\r','')),encoding='utf-8')
def fh(p): return hashlib.sha256(open(p,'rb').read()).hexdigest()
def rows(p): return [json.loads(l) for l in open(p,encoding='utf-8',errors='ignore') if l.strip()] if Path(p).exists() else []
def ev(rs,n): return next((r for r in rs if r.get('event')==n),{})
def jd(p,o): Path(p).write_text(json.dumps(o,ensure_ascii=False,indent=1),encoding='utf-8')

binp='/tmp/dp07a-20261220/fw/build/iothub.bin'; elfp='/tmp/dp07a-20261220/fw/build/iothub.elf'
oldbin='/tmp/dp07-r6/fw/build/iothub.bin'; oldelf='/tmp/dp07-r6/fw/build/iothub.elf'
manifest={
 'date':'2026-12-20','round':'DP-07A','device':EXPECT_DEV,
 'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,
 'source_base_commit':'83c1291ce8cbf220a82c8efc44630fc01e6d1e10',
 'source_base_note':'PR #13 integration/dp07-gateway-20261220 干净隔离克隆',
 'patch':'DP-07A-on-83c1291c.patch（应用检查/反向检查通过；14 文件与交付一致；未修改原工作区和 PR #13）',
 'build_root':'/tmp/dp07a-20261220/fw',
 'production_source_hashes':{f:fh('/tmp/dp07a-20261220/fw/'+f) for f in ('main/data_pipe.c','main/data_pipe.h','main/mqtt.c','main/uart.c','contract/v1/commands.json','sdkconfig')},
 'esp_idf':'v6.0.3-707-gdac489c6718',
 'compiler':'xtensa-esp32-elf-gcc 15.2.0_20251204',
 'build_command':'source /home/tc/esp/esp-idf/export.sh; idf.py -B build build',
 'bin_size':os.path.getsize(binp),'bin_sha256':fh(binp),
 'elf_size':os.path.getsize(elfp),'elf_sha256':fh(elfp),'build_sha_source':'ELF SHA-256 前缀 a34988d29',
 'compile_time':'Dec 20 2026 15:47:32',
 'flash':{'port':'/dev/ttyUSB0 CP2102 10c4:ea60 ID_PATH=pci-0000:00:14.0-usb-0:2:1.0','offset':'0x10000','mode':'app-only preserve NVS/partition','write_bytes':os.path.getsize(binp),'verified':True},
 'boot_verify':{'app_version':EXPECT_VER,'elf_sha256_prefix':EXPECT_SHA,'mqtt_connected':True,'note':'启动日志发现既有 core dump 分区内容 26272 B（未清空分区）；本轮无 panic/WDT/Guru'},
 'resource_compare_vs_dp07':{
   'dp07_build_sha':'7c370682c','dp07_bin_size':os.path.getsize(oldbin),'new_bin_size':os.path.getsize(binp),'bin_delta_bytes':os.path.getsize(binp)-os.path.getsize(oldbin),
   'dp07_elf_size':os.path.getsize(oldelf),'new_elf_size':os.path.getsize(elfp),'elf_delta_bytes':os.path.getsize(elfp)-os.path.getsize(oldelf),
   'flash_code':{'old':822580,'new':822896,'delta':316},'flash_data':{'old':216360,'new':216360,'delta':0},
   'iram':{'old':118995,'new':118995,'delta':0},'dram':{'old':89613,'new':89637,'delta':24},'bss':{'old':64152,'new':64176,'delta':24},
   'total_image':{'old':1183436,'new':1183752,'delta':316},'new_tasks':0,'source':'phase_0_size_old.log / phase_0_size_new.log'},
 'host_tests':{'required_rc':0,'gateway_new_pass':['PASS MQTT fragments across BLE subscription and connection changes, UART intact','PASS UART read, ring backlog and first fresh data across route changes'],'extra_rc':0}
}
jd(OUT/'firmware_r7_manifest.json',manifest)

# Host logs
for src,dst in [('host_required.log','phase_0_host_required.log'),('host_extra.log','phase_0_host_extra.log'),('size_new.log','phase_0_size_new.log'),('size_old.log','phase_0_size_old.log')]:
 p=Path('/tmp/dp07a-20261220/logs')/src
 if p.exists(): san_text(p,OUT/dst)
# Build summary
bt=(Path('/tmp/dp07a-20261220/logs/build.log').read_text(errors='ignore').replace('\r','').splitlines())
sel=[l for l in bt if any(k in l for k in ('Project build complete','binary size','Successfully created','Generated /tmp','Project name','Project version'))]
san_text_str('\n'.join(sel)+'\n',OUT/'phase_0_build_summary.txt')

# A flash/boot
boot=Path('/tmp/dp07a-20261220/evidence/A_flash/boot_70s.log').read_text(errors='ignore').replace('\r','')
keys=['App version','Compile time','ELF file SHA256','ESP-IDF','net_config_state','IP_EVENT_STA_GOT_IP','Starting MQTT','MQTT connected','Found core dump','diag: heap','diag: pipe','diag: ble_tx','Guru','WDT','rst:','Loaded app from partition','panic']
san_text_str('\n'.join([l for l in boot.splitlines() if any(k in l for k in keys)])+'\n',OUT/'phase_a_boot_ok.txt')
fl=Path('/tmp/dp07a-20261220/evidence/A_flash/flash_write.log').read_text(errors='ignore').replace('\r','').splitlines()
san_text_str('\n'.join([l for l in fl if any(k in l for k in ('esptool','Serial port','Connected to','Chip type','Features','MAC:','Uploading','Running stub','Changing baud','Configuring flash','Flash will be erased','Wrote','Verifying','Hash of data','Hard resetting'))])+'\n',OUT/'phase_a_flash_write.txt')
san_text('/tmp/dp07a-20261220/evidence/A_flash/port_probe.log',OUT/'port_probe.txt')
san_jsonl('/tmp/dp07a-20261220/evidence/A_pre.jsonl',OUT/'phase_a_pre_config.jsonl')
san_jsonl('/tmp/dp07a-20261220/evidence/A_post_flash.jsonl',OUT/'phase_a_post_flash.jsonl')
for src,dst in [('A_pre_stdout.log','phase_a_pre_config_stdout.log'),('A_post_flash_stdout.log','phase_a_post_flash_stdout.log')]:
 p=Path('/tmp/dp07a-20261220/evidence')/src
 if p.exists(): san_text(p,OUT/dst)
# Device phases
for src,dst in [
 ('E1_f05_f06.jsonl','phase_b_f05_f06.jsonl'),('E1_f05_f06_stdout.log','phase_b_f05_f06_stdout.log'),
 ('E2_cr01.jsonl','phase_c_cr01.jsonl'),('E2_cr01_stdout.log','phase_c_cr01_stdout.log'),
 ('E3_cr02.jsonl','phase_d_cr02_attempt1_raw.jsonl'),('E3_cr02_stdout.log','phase_d_cr02_attempt1_stdout.log'),
 ('E3b_cr02.jsonl','phase_d_cr02_retest.jsonl'),('E3b_cr02_stdout.log','phase_d_cr02_retest_stdout.log'),
 ('A_final_state.jsonl','phase_e_final_state.jsonl'),('A_final_state_stdout.log','phase_e_final_state_stdout.log'),
 ('serial_summary.json','phase_serial_summary.json')]:
 p=Path('/tmp/dp07a-20261220/evidence')/src
 if p.exists():
  if src.endswith('.jsonl'): san_jsonl(p,OUT/dst)
  elif src.endswith('.json'): jd(OUT/dst,mask_obj(json.loads(p.read_text())))
  else: san_text(p,OUT/dst)
# Serial events filtered (preserve key window lines, queue full, rate limit, route, subscribe, pipe, errors)
serp=Path('/tmp/dp07a-20261220/evidence/serial_dp07a.log')
ev_lines=[]
if serp.exists():
 pats=('routes applied','queue full','ble cmd rate limited','data TX subscribe','central connected','central disconnected','diag: pipe','diag: ble_tx','diag: heap','ble_cmd: rx v1 cmd=config.set','rpc resp -> iothub/rpc/resp','MQTT connected','MQTT_EVENT_ERROR','tcp_read','notify failed','msys out of mbufs','Guru','WDT','panic','app_init: App version','app_init: Compile time','app_init: ELF file SHA256','Found core dump')
 for line in serp.read_text(errors='ignore').replace('\r','').splitlines():
  if any(k in line for k in pats): ev_lines.append(line)
san_text_str('\n'.join(ev_lines)+'\n',OUT/'phase_serial_events.txt')

# Parse data for result summary
e1=rows(SRC/'E1_f05_f06.jsonl'); e2=rows(SRC/'E2_cr01.jsonl'); e3=rows(SRC/'E3_cr02.jsonl'); e3b=rows(SRC/'E3b_cr02.jsonl'); fin=rows(SRC/'A_final_state.jsonl')
e1s=ev(e1,'summary'); e2s=ev(e2,'summary'); e3s=ev(e3,'summary'); e3bs=ev(e3b,'summary'); fst=ev(fin,'final_state')
fail=next((r for r in e3b if r.get('event')=='paced_4096' and not r.get('ok')),{})
qsnap=ev(e3b,'throughput_pipe_post')
observe=next((r for r in e3 if r.get('event')=='cr02_throughput'),{})
res={
 'date':'2026-12-20','round':'DP-07A','device':EXPECT_DEV,'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,
 'bin_size':manifest['bin_size'],'bin_sha256':manifest['bin_sha256'],'elf_sha256':manifest['elf_sha256'],
 'source_base_commit':'83c1291ce8cbf220a82c8efc44630fc01e6d1e10','patch':'DP-07A-on-83c1291c.patch',
 'acceptance_conclusion':'FAIL / TEST_PENDING：Host/Contract、构建与多数回归通过；UART1→BLE 4096B paced 第0轮出现首真实失败（3856/4096，输入队列满丢240B），按首失败即停未执行 E01 并发；待开发方分析修复后复测。',
 'stages':{
  'Host_Contract':'PASS：required 命令全部 RC=0，网关新增两条 PASS 出现；extra 回归全部 PASS。',
  'Build_Flash_Boot':'PASS：版本 1.3-83c1291c-dirty，ELF a34988d29，BIN 1,183,872 B；app-only 0x10000 保留 NVS 写入校验；70s 启动版本/ELF/MQTT 正常；启动发现既有 core dump 26272 B（未清空分区）。',
  'Resources':'BIN +320 B；Flash Code +316 B；Flash Data 0；IRAM 0；DRAM +24 B（.bss +24）；总镜像 +316 B；无新增任务。',
  'F05_F06':'PASS：F05 UART/BLE 切换各 3/3；F06 断链/取消重订阅各 3/3；路由恢复 2/5/2。',
  'CR01':'PASS（真机黑盒 + Host 精确时序）：立即取消订阅旧 BLE 0 B、前缀后取消旧续发 0 B、断链重连旧续发 0 B；UART1 旧 4096 B 每次逐字节完整，新 128 B 两端正确；Host 精确分片换订阅用例 PASS。',
  'CR02_idle_other_burst_quick':'PASS（重测）：空闲切换首条128B MQTT/BLE 各3/3；仅改其他来源728B 3/3全保留；突发切换3/3新128B正确；快速切回3/3新128B正确（遵守设备200ms BLE命令限频）。首次脚本失败原因分别为脚本违反限频、未等待旧MQTT聚合排空，原始记录保留在 attempt1。',
  'CR02_UART1_TO_MQTT_4096':'PASS：paced 10/10 逐字节一致，17-18条上行消息/轮，耗时2.276-2.684s。',
  'CR02_UART1_TO_BLE_4096':'FAIL：paced 第0轮收到3856/4096B，first_diff=3840，8.606s超时；其余9轮4096B正确。设备串口在695482ms记录 queue full (port 0) dropped 120+120=240B；pipe[0] overrun +240、pipe[1] tx +40720（应为40960）。',
  'CR02_continuous_burst_observe':'OVERLOAD_OBSERVATION：连续无间隔 10×4096B UART→MQTT 在115200下仅受理12123/40960B，queue full 238事件/28837B overrun（pipe[0] peak=8）。与 MQTT 上行聚合（256B/约100ms）及UART槽位容量一致，作为容量观察保留，不作为通过判据。',
  'E01_concurrency':'NOT_RUN（首失败即停；未执行三路并发回归及剩余项）。'
 },
 'first_failure':{
  'stage':'phase_d / CR02 paced UART1→BLE 4096 B','round':fail.get('round'),'ok':fail.get('ok'),'sent_len':fail.get('sent_len'),'got_len':fail.get('got_len'),
  'first_diff':fail.get('first_diff'),'sent_sha256':fail.get('sent_sha256'),'got_sha256':fail.get('got_sha256'),'elapsed_s':fail.get('elapsed_s'),
  'notif_count':fail.get('notif_count'),'notif_total':fail.get('notif_total'),'extra_ble':fail.get('extra_ble'),'extra_uart':fail.get('extra_uart'),'extra_up':fail.get('extra_up'),
  'pipe_pre':ev(e3b,'throughput_pipe_post').get('pre'),'pipe_post':ev(e3b,'throughput_pipe_post').get('post'),'pipe_delta':ev(e3b,'throughput_pipe_post').get('delta'),
  'serial_queue_full':{'dev_ms':695482,'drops':[120,120],'total':240,'text':'data_pipe: queue full (port 0)'},
  'evidence':['phase_d_cr02_retest.jsonl (paced_4096 round 0)','phase_serial_events.txt','phase_serial_summary.json']
 },
 'harness_notes':[
  'attempt1 的 CR02_QUICK trial1 失败由测试脚本在约140ms内连续两次 BLE config.set 触发设备200ms限频（串口 ble cmd rate limited）；重测遵守限频后3/3通过，原始记录保留。',
  'attempt1 的 CR02_BURST trial2 新标记收到256B由旧 MQTT 聚合尾包未排空导致；重测等待 quiescence 后新标记128B正确，原始记录保留。',
  'attempt1 的连续40KB突发按满线速无间隔发送，超出 MQTT 上行聚合能力并触发队列满；重测改为 paced 10×4096 并保留连续突发为容量观察。'
 ],
 'restore':{'device_left_on':'tb_selfhost:21883','mqtt_ok':fst.get('mqtt_ok'),'uart_ok':fst.get('uart_ok'),'uart_runtime_ok':fst.get('uart_runtime_ok'),
  'routes':fst.get('datapipe',{}).get('saved'),'routes_ok':fst.get('routes_ok'),'network_match_baseline':fst.get('network_match_baseline'),
  'shared_attrs_empty':fst.get('shared_attrs_empty'),'no_reboot':fst.get('no_reboot'),'tb_latest_age_s':fst.get('tb_latest_age_s'),'overall_ok':fst.get('overall_ok')},
 'result_flags':{'Host_Contract':'PASS','Build':'PASS','F05_F06':'PASS','CR01':'PASS','CR02_MQTT_4096':'PASS','CR02_BLE_4096':'FAIL','E01':'NOT_RUN','FinalRestore':'PASS'}
}
jd(OUT/'result_summary.json',res)

readme=f'''# DP-07A 真机验收证据包（脱敏，含首失败）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`
- 部署镜像：`1.3-83c1291c-dirty` / `build_sha a34988d29` / BIN 1,183,872 B / SHA-256 `6cc81cdb…`
- 源码：PR #13 `83c1291ce8cbf220a82c8efc44630fc01e6d1e10` 干净隔离克隆 + `DP-07A-on-83c1291c.patch`；原工作区和 PR #13 未改；未提交生产源码或文档
- 说明：本目录为 DP-07A 本轮脱敏证据；不含凭据、token、设备 MAC、SSID、STA IP、网关、NVS 或固件镜像。前六轮证据保留在证据分支根目录及 `round2/`–`round6/`。

## 结论：**FAIL / TEST_PENDING（首失败即停）**

| 阶段 | 结果 | 摘要 |
|---|---|---|
| Host/Contract | **PASS** | required 全部 RC=0，含网关新增两条 DP-07A PASS；extra 回归全部 PASS |
| 构建/烧录/启动 | **PASS** | 版本 `1.3-83c1291c-dirty` / `a34988d29`；BIN +320 B；IRAM 0、DRAM +24 B；app-only 烧录、启动与 MQTT 正常 |
| F05/F06 | **PASS** | F05 UART/BLE 切换各 3/3；F06 断链/取消重订阅各 3/3 |
| CR-01 | **PASS** | 立即取消订阅旧 BLE 0 B；前缀后取消旧续发 0 B；断链重连旧续发 0 B；UART1 旧 4096 B 逐次完整；新 128 B 两端正确；Host 精确分片用例 PASS |
| CR-02 空闲/其他来源/突发/快速切回 | **PASS（重测）** | 空闲切换首条 128 B 各 3/3；仅改其他来源 728 B 3/3 全保留；突发切换 3/3；快速切回 3/3。首轮失败为脚本限频/未排空，原始记录保留 |
| CR-02 UART1→MQTT 4096 B | **PASS** | paced 10/10 逐字节一致 |
| CR-02 UART1→BLE 4096 B | **FAIL** | **第 0 轮仅收到 3856/4096 B（first_diff=3840，8.606 s 超时）**；设备 `queue full (port 0)` 丢弃 120+120=240 B；`pipe[0] overrun +240`、`pipe[1] tx +40720`；其余 9 轮通过 |
| 三路并发 E01 | **NOT_RUN** | 按首失败即停约定未执行 |
| 最终恢复 | **PASS** | TB `tb_selfhost:21883`、UART 115200 8N1、路由 2/5/2、网络字段与基线一致、共享属性空、无重启、TB telemetry 2.3 s |

## 首失败
- 场景：`phase_d_cr02_retest.jsonl` `CR02_UART1_TO_BLE_4096` round 0。
- 发送 4096 B，BLE 收到 3856 B（33 条通知），`first_diff=3840`，耗时 8.606 s（8 s 超时窗口）。
- 设备串口 695482 ms：`W data_pipe: queue full (port 0), dropped 120 byte(s)` 两次（合计 240 B）。
- 同一窗口 pipe 差值：`pipe[0] overrun +240`、`pipe[1] tx +40720`（应 40960）、`pipe[1] drop 0`、`busy_timeout 0`；后续 9 轮 4096 B 全部正确。
- 连续无间隔 10×4096 B UART→MQTT 观察：仅受理 12123/40960 B，238 次 queue full / 28837 B overrun（保留为容量观察，不等同于 paced 回归判据）。

## 说明
- 首次 attempt1 的失败（脚本违反 BLE 200 ms 命令限频、旧 MQTT 聚合尾包未排空、连续 40KB 突发判据过高）已保留在 `phase_d_cr02_attempt1_*`；重测修正脚本后仍发现上述 UART1→BLE 首轮真实失败。
- 启动日志发现既有 core dump 分区内容 26,272 B（未清空分区）；本轮无 panic/WDT/Guru。
- 原生产源码/文档/`main` 未改；设备已恢复并核验基线。

## 文件
`firmware_r7_manifest.json`、`port_probe.txt`、`phase_a_flash_write.txt`、`phase_a_boot_ok.txt`、`phase_a_pre_config.jsonl`、`phase_a_post_flash.jsonl`、`phase_0_host_required.log`、`phase_0_host_extra.log`、`phase_0_build_summary.txt`、`phase_0_size_new.log`、`phase_0_size_old.log`、`phase_b_f05_f06.jsonl`、`phase_c_cr01.jsonl`、`phase_d_cr02_attempt1_raw.jsonl`、`phase_d_cr02_retest.jsonl`、`phase_e_final_state.jsonl`、`phase_serial_events.txt`、`phase_serial_summary.json`、`result_summary.json`、`SHA256SUMS`。
'''
(OUT/'README.md').write_text(readme,encoding='utf-8')
lines=[]
for p in sorted(OUT.iterdir()):
 if p.name=='SHA256SUMS' or not p.is_file(): continue
 lines.append(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}')
(OUT/'SHA256SUMS').write_text('\n'.join(lines)+'\n')
print('BUNDLE_BUILT',len(lines),'files; first_failure',{'round':fail.get('round'),'got_len':fail.get('got_len'),'first_diff':fail.get('first_diff'),'pipe_delta':ev(e3b,'throughput_pipe_post').get('delta')})
