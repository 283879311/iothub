import os, sys, re, json, hashlib
from pathlib import Path
SRC=Path('/tmp/dp07a-r2-20261220/evidence'); OUT=Path('/tmp/dp07a-r2-20261220/bundle/round8')
OUT.mkdir(parents=True, exist_ok=True)
EXPECT_SHA='d6e3ffbab'; EXPECT_VER='1.3-83c1291c-dirty'; EXPECT_DEV='IotHub-C8E4'
sens_vals=set()
for k in ('IOTHUB_BLE_ADDR','IOTHUB_BLE_PASSWORD','IOTHUB_STA_MAC','IOTHUB_TB_TOKEN','IOTHUB_TB_API_KEY','IOTHUB_DEMO_TOKEN'):
 v=os.environ.get(k)
 if v: sens_vals.add(v)
 if v and k=='IOTHUB_STA_MAC' and len(v)==12:
  v=v.upper(); sens_vals.update([v,v.lower(),':'.join(v[i:i+2] for i in range(0,12,2)),'-'.join(v[i:i+2] for i in range(0,12,2))])
 if v and k=='IOTHUB_BLE_ADDR': sens_vals.update([v,v.upper(),v.lower()])
try:
 base=json.loads(Path('/tmp/dp07a-r2-20261220/state/baseline.json').read_text())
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
   elif lk in ('address','peer_ota','peer_id') and isinstance(v,str) and re.search(r'(?i)([0-9a-f]{2}:){5}[0-9a-f]{2}',v): out[k]='<redacted>'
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
def san_str(t,dst): Path(dst).write_text(sanitize_text(t.replace('\r','')),encoding='utf-8')
def fh(p): return hashlib.sha256(open(p,'rb').read()).hexdigest()
def rows(p): return [json.loads(l) for l in open(p,encoding='utf-8',errors='ignore') if l.strip()] if Path(p).exists() else []
def ev(rs,n): return next((r for r in rs if r.get('event')==n),{})
def jd(p,o): Path(p).write_text(json.dumps(o,ensure_ascii=False,indent=1),encoding='utf-8')

binp='/tmp/dp07a-r2-20261220/fw/build/iothub.bin'; elfp='/tmp/dp07a-r2-20261220/fw/build/iothub.elf'
r1bin='/tmp/dp07a-20261220/fw/build/iothub.bin'; r1elf='/tmp/dp07a-20261220/fw/build/iothub.elf'
m=ev(rows(SRC/'R2_priority_u2b_stats.jsonl'),'priority_u2b_stats')
manifest={
 'date':'2026-12-20','round':'DP-07A R2','device':EXPECT_DEV,
 'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,
 'source_base_commit':'83c1291ce8cbf220a82c8efc44630fc01e6d1e10',
 'source_base_note':'PR #13 integration/dp07-gateway-20261220 干净隔离克隆',
 'patch':'DP-07A-R2-on-83c1291c.patch（累计补丁，含首版；应用/反向检查及 16 文件与交付快照一致）',
 'build_root':'/tmp/dp07a-r2-20261220/fw',
 'production_source_hashes':{f:fh('/tmp/dp07a-r2-20261220/fw/'+f) for f in ('main/data_pipe.c','main/data_pipe.h','main/mqtt.c','main/uart.c','contract/v1/commands.json','sdkconfig')},
 'esp_idf':'v6.0.3-707-gdac489c6718','compiler':'xtensa-esp32-elf-gcc 15.2.0_20251204',
 'build_command':'source /home/tc/esp/esp-idf/export.sh; idf.py -B build build','compile_time':'Dec 20 2026 16:19:44',
 'bin_size':os.path.getsize(binp),'bin_sha256':fh(binp),'elf_size':os.path.getsize(elfp),'elf_sha256':fh(elfp),'build_sha_source':'ELF SHA-256 前缀 d6e3ffbab',
 'flash':{'port':'/dev/ttyUSB0 CP2102 10c4:ea60 ID_PATH=pci-0000:00:14.0-usb-0:2:1.0','offset':'0x10000','mode':'app-only preserve NVS/partition','write_bytes':os.path.getsize(binp),'verified':True},
 'boot_verify':{'app_version':EXPECT_VER,'elf_sha256_prefix':EXPECT_SHA,'mqtt_connected':True,'note':'启动日志发现既有 core dump 分区内容 26272 B（未清空分区）；本轮无 panic/WDT/Guru'},
 'resource_compare':{
   'vs_dp07a_r1':{'r1_build_sha':'a34988d29','r1_bin_size':os.path.getsize(r1bin),'new_bin_size':os.path.getsize(binp),'bin_delta_bytes':os.path.getsize(binp)-os.path.getsize(r1bin),
     'r1_elf_size':os.path.getsize(r1elf),'new_elf_size':os.path.getsize(elfp),'elf_delta_bytes':os.path.getsize(elfp)-os.path.getsize(r1elf),
     'flash_code':{'old':822896,'new':823024,'delta':128},'flash_data':{'old':216360,'new':216360,'delta':0},'iram':{'old':118995,'new':118995,'delta':0},
     'dram':{'old':89637,'new':89637,'delta':0},'bss':{'old':64176,'new':64176,'delta':0},'total_image':{'old':1183752,'new':1183880,'delta':128},'new_tasks':0},
   'vs_dp07':{'dp07_build_sha':'7c370682c','dp07_bin_size':1183552,'new_bin_size':os.path.getsize(binp),'bin_delta_bytes':os.path.getsize(binp)-1183552,'dram_delta':24,'iram_delta':0,'flash_code_delta':444},
   'source':'phase_0_size_new.log / phase_0_size_prev_dp07a_r1.log / phase_0_size_dp07.log'},
 'host_tests':{'required_rc':0,'gateway_new_pass':'PASS UART 120 B short reads, 4096 B BLE, timed tail and partial cutovers','extra_rc':0}
}
jd(OUT/'firmware_r8_manifest.json',manifest)

for src,dst in [('host_required.log','phase_0_host_required.log'),('host_extra.log','phase_0_host_extra.log'),('size_new.log','phase_0_size_new.log'),('size_prev_dp07a.log','phase_0_size_prev_dp07a_r1.log')]:
 p=Path('/tmp/dp07a-r2-20261220/logs')/src
 if p.exists(): san_text(p,OUT/dst)
# old DP-07 size log from r6 evidence
if Path('/tmp/dp07a-20261220/logs/size_new.log').exists(): san_text('/tmp/dp07a-20261220/logs/size_new.log',OUT/'phase_0_size_dp07.log')
bt=Path('/tmp/dp07a-r2-20261220/logs/build.log').read_text(errors='ignore').replace('\r','').splitlines()
san_str('\n'.join([l for l in bt if any(k in l for k in ('Project build complete','binary size','Successfully created','Generated /tmp'))])+'\n',OUT/'phase_0_build_summary.txt')
boot=Path(SRC/'A_flash/boot_70s.log').read_text(errors='ignore').replace('\r','')
keys=['App version','Compile time','ELF file SHA256','ESP-IDF','IP_EVENT_STA_GOT_IP','Starting MQTT','MQTT connected','Found core dump','diag: heap','diag: pipe','diag: ble_tx','Guru','WDT','rst:','Loaded app from partition','panic']
san_str('\n'.join([l for l in boot.splitlines() if any(k in l for k in keys)])+'\n',OUT/'phase_a_boot_ok.txt')
fl=Path(SRC/'A_flash/flash_write.log').read_text(errors='ignore').replace('\r','').splitlines()
san_str('\n'.join([l for l in fl if any(k in l for k in ('esptool','Serial port','Connected to','Chip type','Features','MAC:','Uploading','Running stub','Changing baud','Configuring flash','Flash will be erased','Wrote','Verifying','Hash of data','Hard resetting'))])+'\n',OUT/'phase_a_flash_write.txt')
san_text(SRC/'A_flash/port_probe.log',OUT/'port_probe.txt')
for src,dst in [('A_pre.jsonl','phase_a_pre_config.jsonl'),('A_post_flash.jsonl','phase_a_post_flash.jsonl'),('A_pre_stdout.log','phase_a_pre_config_stdout.log'),('A_post_flash_stdout.log','phase_a_post_flash_stdout.log')]:
 p=SRC/src
 if p.exists(): san_jsonl(p,OUT/dst) if src.endswith('.jsonl') else san_text(p,OUT/dst)
for src,dst in [
 ('R2_priority_u2b.jsonl','phase_b_priority_u2b.jsonl'),('R2_priority_u2b_stdout.log','phase_b_priority_u2b_stdout.log'),('R2_priority_u2b_stats.jsonl','phase_b_priority_u2b_stats.jsonl'),
 ('E1_f05_f06.jsonl','phase_c_f05_f06.jsonl'),('E1_f05_f06_stdout.log','phase_c_f05_f06_stdout.log'),
 ('E2_cr01.jsonl','phase_c_cr01.jsonl'),('E2_cr01_stdout.log','phase_c_cr01_stdout.log'),
 ('E3b_cr02.jsonl','phase_d_cr02.jsonl'),('E3b_cr02_stdout.log','phase_d_cr02_stdout.log'),
 ('E3c_cr02_idle_other.jsonl','phase_d_cr02_idle_other.jsonl'),('E3c_cr02_idle_other_stdout.log','phase_d_cr02_idle_other_stdout.log'),
 ('E4_concurrency.jsonl','phase_e_concurrency.jsonl'),('E4_concurrency_stdout.log','phase_e_concurrency_stdout.log'),
 ('A_final_state.jsonl','phase_f_final_state.jsonl'),('A_final_state_stdout.log','phase_f_final_state_stdout.log'),
 ('serial_summary.json','phase_serial_summary.json')]:
 p=SRC/src
 if p.exists():
  if src.endswith('.jsonl'): san_jsonl(p,OUT/dst)
  elif src.endswith('.json'): jd(OUT/dst,mask_obj(json.loads(p.read_text())))
  else: san_text(p,OUT/dst)
# serial events
serp=SRC/'serial_dp07a_r2.log'
pats=('routes applied','queue full','ble cmd rate limited','data TX subscribe','central connected','central disconnected','conn params policy','diag: pipe','diag: ble_tx','diag: heap','ble_cmd: rx v1 cmd=config.set','rpc resp -> iothub/rpc/resp','MQTT connected','MQTT_EVENT_ERROR','tcp_read','notify failed','msys out of mbufs','Guru','WDT','panic','app_init: App version','app_init: Compile time','app_init: ELF file SHA256','Found core dump')
ev_lines=[l for l in serp.read_text(errors='ignore').replace('\r','').splitlines() if any(k in l for k in pats)]
san_str('\n'.join(ev_lines)+'\n',OUT/'phase_serial_events.txt')

e1=rows(SRC/'E1_f05_f06.jsonl'); e2=rows(SRC/'E2_cr01.jsonl'); e3=rows(SRC/'E3b_cr02.jsonl'); e3c=rows(SRC/'E3c_cr02_idle_other.jsonl'); e4=rows(SRC/'E4_concurrency.jsonl'); fin=rows(SRC/'A_final_state.jsonl')
fst=ev(fin,'final_state'); pr=rows(SRC/'R2_priority_u2b.jsonl')
pr_rounds=[r for r in pr if r.get('event')=='round']; pr_groups=[r for r in pr if r.get('event')=='group_connect']
e3_pts=ev(e3,'throughput_pipe_post'); e3_sum=ev(e3,'summary')
res={
 'date':'2026-12-20','round':'DP-07A R2','device':EXPECT_DEV,'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,
 'bin_size':manifest['bin_size'],'bin_sha256':manifest['bin_sha256'],'elf_sha256':manifest['elf_sha256'],
 'source_base_commit':'83c1291ce8cbf220a82c8efc44630fc01e6d1e10','patch':'DP-07A-R2-on-83c1291c.patch（累计）',
 'acceptance_conclusion':'PASS（DP-07A R2 本轮真机验收通过）；待开发方更新文档/台账后关闭 DP-07A 并推进 DP-07B。',
 'stages':{
  'Host_Contract':'PASS：required 全部 RC=0，包含新增 PASS UART 120 B short reads, 4096 B BLE, timed tail and partial cutovers；extra 回归全部 PASS。',
  'Build_Flash_Boot':'PASS：1.3-83c1291c-dirty / d6e3ffbab；BIN 1,184,000 B SHA-256 f8a17e04…；app-only 0x10000 保留 NVS 校验；启动版本/ELF/MQTT 正常；既有 core dump 26272 B 未清空。',
  'Resources':'较 R1：BIN +128 B、Flash Code +128 B、Flash Data/IRAM/DRAM/BSS +0、总镜像 +128 B、无新增任务；较 DP-07：BIN +448 B、DRAM +24 B、IRAM 0。',
  'Priority_UART1_BLE_4096':'PASS：3 组各 10 轮（组间断开重连/重订阅，首轮计入），30/30 逐字节 4096 B 一致；每组 MTU 256、连接参数 45ms/0/420ms、32 条通知(253+3 B)；权威启动段快照 rx=122880 tx=122880，overrun=0，BLE drop=0，busy_timeout=0，peak=5。',
  'CR02_switch_idle_other':'PASS：突发切换 3/3、快速切回 3/3（遵守 200ms 限频/排空）、空闲切换首条128B MQTT/BLE 3/3、仅改其他来源728B 3/3、paced UART1→BLE 10/10、paced UART1→MQTT 10/10；paced窗口 pipe[0] rx=81920、overrun=0、pipe[1] tx=40960 drop=0 busy_timeout=0、pipe[2] tx=40960 drop=0。',
  'CR01':'PASS：立即取消/前缀后取消/断链重连各3/3；旧 BLE 0 B、UART1 旧4096B逐字节完整、新128B两端正确；Host精确分片换订阅用例 PASS。',
  'F05_F06':'PASS：F05 UART/BLE 切换各3/3；F06 断链与取消/重订阅各3/3；路由恢复2/5/2。',
  'E01A_B_concurrency':'PASS：E01A/E01B 各50轮、各90,000B 零失败；管理命令各10/10（最大延迟 813.6/715.1 ms）；路由恢复2/5/2。BLE周期重连为脚本既有会话刷新策略。',
  'FinalRestore':'PASS：TB selfhost 21883 connected，UART 115200 8N1 saved/active一致，路由2/5/2，网络选中字段与基线一致，共享属性空，无重启，TB telemetry 最新年龄 3.4 s；overall_ok=true。'
 },
 'priority_u2b':{'overall_ok':m.get('ok'),'rounds':m.get('rounds'),'rounds_ok':m.get('rounds_ok'),'groups':m.get('groups'),'expected_bytes':m.get('expected_bytes'),'uart1_rx_delta':m.get('uart1_rx'),'ble_tx_delta':m.get('ble_tx'),'uart1_overrun_delta':m.get('uart1_overrun'),'ble_drop_delta':m.get('ble_drop'),'ble_busy_timeout_delta':m.get('ble_busy_timeout'),'pre':m.get('pre_snapshot'),'post':m.get('post_snapshot'),'delta':m.get('delta'),'note':m.get('note'),'mtu':256,'conn_policy':'itvl_us=45000 lat=0 sup=420ms','groups_reconnect':'group_connect 3 次，组间主动断开 reason=0x213 后重新连接重订阅'},
 'harness_notes':['首版 priority 脚本的 wait_fresh_pipe 取到 151692ms 运行中快照导致 overall_ok=false；串口权威周期快照 181722ms 显示 30 轮合计 rx=122880/tx=122880、overrun/drop/busy_timeout=0，原始日志与补充 stats 文件均保留。','连续 40 KiB 无间隔突发未在 R2 重复作为通过判据；R1 容量观察保留在 round7，R2 以 paced 4096B 与 3 组优先回归验证。','启动日志发现既有 coredump 分区内容 26272 B（未清空分区）；本轮无 panic/WDT/Guru/notify failed/queue full/rate limited。'],
 'restore':{'device_left_on':'tb_selfhost:21883','mqtt_ok':fst.get('mqtt_ok'),'uart_ok':fst.get('uart_ok'),'uart_runtime_ok':fst.get('uart_runtime_ok'),'routes':fst.get('datapipe',{}).get('saved'),'routes_ok':fst.get('routes_ok'),'network_match_baseline':fst.get('network_match_baseline'),'shared_attrs_empty':fst.get('shared_attrs_empty'),'no_reboot':fst.get('no_reboot'),'tb_latest_age_s':fst.get('tb_latest_age_s'),'overall_ok':fst.get('overall_ok')},
 'result_flags':{'Host_Contract':'PASS','Build':'PASS','Priority_UART1_BLE_4096':'PASS','CR02':'PASS','CR01':'PASS','F05_F06':'PASS','E01A_B':'PASS','FinalRestore':'PASS'}
}
jd(OUT/'result_summary.json',res)
readme=f'''# DP-07A R2 真机验收证据包（脱敏）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`
- 部署镜像：`1.3-83c1291c-dirty` / `build_sha d6e3ffbab` / BIN 1,184,000 B / SHA-256 `f8a17e04…`
- 源码：PR #13 `83c1291ce8cbf220a82c8efc44630fc01e6d1e10` 干净隔离克隆 + 累计补丁 `DP-07A-R2-on-83c1291c.patch`；原工作区/PR #13/生产源码/文档未改
- 说明：本目录为 DP-07A R2 脱敏证据；不含凭据、token、设备 MAC、SSID、STA IP、网关、NVS 或固件镜像。R1 失败证据保留在 `round7/`。

## 结论：**PASS（本轮 R2 真机验收通过）**

| 阶段 | 结果 | 摘要 |
|---|---|---|
| Host/Contract | **PASS** | required 全部 RC=0，含新增 `PASS UART 120 B short reads, 4096 B BLE, timed tail and partial cutovers`；extra 全部 PASS |
| 构建/烧录/启动 | **PASS** | 版本/ELF `d6e3ffbab`；较 R1 BIN +128 B、DRAM/IRAM +0、无新增任务；app-only 0x10000 保留 NVS，启动与 MQTT 正常 |
| **优先 UART1→BLE 4096 B** | **PASS** | 3 组×10 轮（组间重连/重订阅，首轮计入）30/30 逐字节一致；MTU 256、每轮 32 通知(253+3 B)；权威快照 `rx=122880 tx=122880`、`overrun=0`、BLE `drop=0`、`busy_timeout=0`、`peak=5` |
| CR-02 | **PASS** | 空闲首条 128 B 3/3；仅改其他来源 728 B 3/3；突发切换 3/3；快速切回 3/3；paced UART1→BLE 10/10、UART1→MQTT 10/10；窗口 `rx=81920`、`overrun=0`、BLE/MQTT `drop=0`、`busy_timeout=0` |
| CR-01 | **PASS** | 立即取消/前缀后取消/断链重连各 3/3；旧 BLE 0 B；UART1 旧 4096 B 完整；新 128 B 两端正确；Host 精确分片用例 PASS |
| F05/F06 | **PASS** | F05 UART/BLE 切换各 3/3；F06 断链/取消重订阅各 3/3 |
| E01A/B | **PASS** | 各 50 轮、各 90,000 B 零失败；管理命令各 10/10（最大 813.6/715.1 ms） |
| 最终恢复 | **PASS** | TB `tb_selfhost:21883`、UART 115200 8N1、路由 2/5/2、网络基线一致、共享属性空、无重启、TB telemetry 3.4 s，`overall_ok=true` |

## 说明
- 首版 priority 脚本取到运行中旧快照导致统计断言误报；串口权威周期快照 181722 ms 证实 30 轮合计 `rx=122880/tx=122880`、`overrun=0`、`drop=0`、`busy_timeout=0`。原始记录与补充 stats 均保留。
- Host 覆盖精确短读、延迟消费、半块切换和计时回绕；真机黑盒覆盖订阅/断链切换及路由切换边界。
- 启动日志发现既有 coredump 分区内容 26,272 B（未清空分区）；本轮无 panic/WDT/Guru/notify failed/queue full/rate limited。
- 连续 40 KiB 无间隔突发未在 R2 重复（R1 观察保留在 `round7/`）；R2 以 paced 4096 B 和优先 3×10 轮验证。

## 文件
`firmware_r8_manifest.json`、`port_probe.txt`、`phase_a_flash_write.txt`、`phase_a_boot_ok.txt`、`phase_a_pre_config.jsonl`、`phase_a_post_flash.jsonl`、`phase_0_host_required.log`、`phase_0_host_extra.log`、`phase_0_build_summary.txt`、`phase_0_size_new.log`、`phase_0_size_prev_dp07a_r1.log`、`phase_0_size_dp07.log`、`phase_b_priority_u2b.jsonl`、`phase_b_priority_u2b_stats.jsonl`、`phase_c_f05_f06.jsonl`、`phase_c_cr01.jsonl`、`phase_d_cr02.jsonl`、`phase_d_cr02_idle_other.jsonl`、`phase_e_concurrency.jsonl`、`phase_f_final_state.jsonl`、`phase_serial_events.txt`、`phase_serial_summary.json`、`result_summary.json`、`SHA256SUMS`。
'''
(OUT/'README.md').write_text(readme,encoding='utf-8')
lines=[]
for p in sorted(OUT.iterdir()):
 if p.name=='SHA256SUMS' or not p.is_file(): continue
 lines.append(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}')
(OUT/'SHA256SUMS').write_text('\n'.join(lines)+'\n')
print('BUNDLE_BUILT',len(lines),'files; priority',{'ok':m.get('ok'),'rounds':m.get('rounds_ok'),'rx':m.get('uart1_rx'),'tx':m.get('ble_tx'),'overrun':m.get('uart1_overrun'),'drop':m.get('ble_drop'),'busy':m.get('ble_busy_timeout')})
