import os, sys, re, json, hashlib
from pathlib import Path
SRC=Path('/tmp/dp07b-20261220/evidence'); OUT=Path('/tmp/dp07b-20261220/bundle/round9')
OUT.mkdir(parents=True, exist_ok=True)
EXPECT_SHA='9a7f2504c'; EXPECT_VER='1.3-c0c212ba-dirty'; EXPECT_DEV='IotHub-C8E4'
sens_vals=set()
for k in ('IOTHUB_BLE_ADDR','IOTHUB_BLE_PASSWORD','IOTHUB_STA_MAC','IOTHUB_TB_TOKEN','IOTHUB_TB_API_KEY','IOTHUB_DEMO_TOKEN'):
 v=os.environ.get(k)
 if v: sens_vals.add(v)
 if v and k=='IOTHUB_STA_MAC' and len(v)==12:
  v=v.upper(); sens_vals.update([v,v.lower(),':'.join(v[i:i+2] for i in range(0,12,2)),'-'.join(v[i:i+2] for i in range(0,12,2))])
 if v and k=='IOTHUB_BLE_ADDR': sens_vals.update([v,v.upper(),v.lower()])
try:
 base=json.loads(Path('/tmp/dp07b-20261220/state/baseline.json').read_text())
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

binp='/tmp/dp07b-20261220/fw/build/iothub.bin'; elfp='/tmp/dp07b-20261220/fw/build/iothub.elf'
r2bin='/tmp/dp07a-r2-20261220/fw/build/iothub.bin'; r2elf='/tmp/dp07a-r2-20261220/fw/build/iothub.elf'
manifest={
 'date':'2026-12-20','round':'DP-07B','device':EXPECT_DEV,'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,
 'source_base_commit':'c0c212ba9c62131ef9e0b5809cd3f24324649830','source_base_note':'DP-07A R2 归档后本地基线；干净隔离克隆',
 'patch':'DP-07B-on-c0c212ba.patch（应用/反向检查及 14 文件交付快照一致）','build_root':'/tmp/dp07b-20261220/fw',
 'production_source_hashes':{f:fh('/tmp/dp07b-20261220/fw/'+f) for f in ('main/data_pipe.c','main/data_pipe.h','main/mqtt.c','main/uart.c','contract/v1/commands.json','sdkconfig')},
 'esp_idf':'v6.0.3-707-gdac489c6718','compiler':'xtensa-esp32-elf-gcc 15.2.0_20251204',
 'build_command':'source /home/tc/esp/esp-idf/export.sh; idf.py -B build build','compile_time':'Dec 20 2026 19:38:59',
 'bin_size':os.path.getsize(binp),'bin_sha256':fh(binp),'elf_size':os.path.getsize(elfp),'elf_sha256':fh(elfp),'build_sha_source':'ELF SHA-256 前缀 9a7f2504c',
 'flash':{'port':'/dev/ttyUSB0 CP2102 10c4:ea60 ID_PATH=pci-0000:00:14.0-usb-0:2:1.0','offset':'0x10000','mode':'app-only preserve NVS/partition','write_bytes':os.path.getsize(binp),'verified':True},
 'boot_verify':{'app_version':EXPECT_VER,'elf_sha256_prefix':EXPECT_SHA,'mqtt_connected':True,'note':'启动日志发现既有 core dump 分区内容 26272 B（未清空分区）；本轮无 panic/WDT/Guru'},
 'resource_compare_vs_r2':{
   'r2_build_sha':'d6e3ffbab','r2_bin_size':os.path.getsize(r2bin),'new_bin_size':os.path.getsize(binp),'bin_delta_bytes':os.path.getsize(binp)-os.path.getsize(r2bin),
   'r2_elf_size':os.path.getsize(r2elf),'new_elf_size':os.path.getsize(elfp),'elf_delta_bytes':os.path.getsize(elfp)-os.path.getsize(r2elf),
   'flash_code':{'old':823024,'new':823348,'delta':324},'flash_data':{'old':216360,'new':216376,'delta':16},'iram':{'old':118995,'new':118995,'delta':0},
   'dram':{'old':89637,'new':89901,'delta':264},'bss':{'old':64176,'new':64440,'delta':264},'data':{'old':25461,'new':25461,'delta':0},
   'total_image':{'old':1183880,'new':1184220,'delta':340},'new_tasks':0,'mqtt_static_agg_delta':256,
   'mqtt_dp_flush_stack':{'bytes':2560,'changed':False,'note':'复用既有发送任务栈 2560 B；diag stack-watch 表不含 mqtt_dp_flush，无法读取该任务高水位；末次启动记录 mqtt_task 最小余量 772 B，无栈溢出/panic。'},
   'source':'phase_0_size_new.log / phase_0_size_prev_r2.log'},
 'host_tests':{'required_rc':0,'new_pass':['PASS DP-07B SDK stall, local bidirectional progress and session change','PASS DP-07B 300/1200/2400 baud 4096 B, 8E2 deadline and 115200 restore'],'extra_rc':0}
}
jd(OUT/'firmware_r9_manifest.json',manifest)

for src,dst in [('host_required.log','phase_0_host_required.log'),('host_extra.log','phase_0_host_extra.log'),('size_new.log','phase_0_size_new.log'),('size_prev_dp07a_r2.log','phase_0_size_prev_dp07a_r2.log')]:
 p=Path('/tmp/dp07b-20261220/logs')/src
 if p.exists(): san_text(p,OUT/dst)
bt=Path('/tmp/dp07b-20261220/logs/build.log').read_text(errors='ignore').replace('\r','').splitlines()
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
# device phases
filemap=[
 ('R2b_priority_u2b.jsonl','phase_b_priority_u2b.jsonl'),('R2b_priority_u2b_stdout.log','phase_b_priority_u2b_stdout.log'),
 ('B_low_baud.jsonl','phase_c_low_baud.jsonl'),('B_low_baud_stdout.log','phase_c_low_baud_stdout.log'),
 ('C_cr03_local_attempt1_overload.jsonl','phase_d_cr03_attempt1_overload.jsonl'),('C_cr03_local_attempt1_overload_stdout.log','phase_d_cr03_attempt1_overload_stdout.log'),
 ('C_cr03_local.jsonl','phase_d_cr03_local.jsonl'),('C_cr03_local_stdout.log','phase_d_cr03_local_stdout.log'),
 ('E1_f05_f06_attempt1_host_queue.jsonl','phase_e_f05_f06_attempt1_host_queue.jsonl'),('E1_f05_f06_attempt1_host_queue_stdout.log','phase_e_f05_f06_attempt1_host_queue_stdout.log'),
 ('E1_f05_f06.jsonl','phase_e_f05_f06.jsonl'),('E1_f05_f06_stdout.log','phase_e_f05_f06_stdout.log'),
 ('E2_cr01.jsonl','phase_e_cr01.jsonl'),('E2_cr01_stdout.log','phase_e_cr01_stdout.log'),
 ('E3b_cr02.jsonl','phase_e_cr02.jsonl'),('E3b_cr02_stdout.log','phase_e_cr02_stdout.log'),
 ('E3c_cr02_idle_other.jsonl','phase_e_cr02_idle_other.jsonl'),('E3c_cr02_idle_other_stdout.log','phase_e_cr02_idle_other_stdout.log'),
 ('E4_concurrency.jsonl','phase_e_e01_concurrency.jsonl'),('E4_concurrency_stdout.log','phase_e_e01_concurrency_stdout.log'),
 ('F_tb_regression.jsonl','phase_f_tb_regression.jsonl'),
 ('A_final_state.jsonl','phase_f_final_state.jsonl'),('A_final_state_stdout.log','phase_f_final_state_stdout.log'),
 ('serial_summary.json','phase_serial_summary.json')]
for src,dst in filemap:
 p=SRC/src
 if not p.exists(): continue
 if src.endswith('.jsonl'): san_jsonl(p,OUT/dst)
 elif src.endswith('.json'): jd(OUT/dst,mask_obj(json.loads(p.read_text())))
 else: san_text(p,OUT/dst)
# serial events
serp=SRC/'serial_dp07b.log'
pats=('app_init: App version','app_init: Compile time','app_init: ELF file SHA256','routes applied','queue full','ble cmd rate limited','data TX subscribe','central connected','central disconnected','conn params policy','diag: pipe','diag: ble_tx','diag: heap','diag: stack water','ble_cmd: rx v1 cmd=config.set','rpc resp -> iothub/rpc/resp','MQTT connected','MQTT_EVENT_ERROR','tcp_read','notify failed','msys out of mbufs','Guru','WDT','panic','Found core dump','dataplane drop')
ev_lines=[l for l in serp.read_text(errors='ignore').replace('\r','').splitlines() if any(k in l for k in pats)]
san_str('\n'.join(ev_lines)+'\n',OUT/'phase_serial_events.txt')

ss=json.loads((SRC/'serial_summary.json').read_text()) if (SRC/'serial_summary.json').exists() else {}
pri=ev(rows(SRC/'R2b_priority_u2b.jsonl'),'summary')
low=rows(SRC/'B_low_baud.jsonl'); low_sum=ev(low,'summary'); low_rounds=[r for r in low if r.get('event')=='low_baud_round']; low_reboots=[r for r in low if r.get('event')=='after_reboot']
cr03=ev(rows(SRC/'C_cr03_local.jsonl'),'summary'); cr03_trials=[r for r in rows(SRC/'C_cr03_local.jsonl') if r.get('event')=='cr03_trial']
e1=ev(rows(SRC/'E1_f05_f06.jsonl'),'summary'); e2=ev(rows(SRC/'E2_cr01.jsonl'),'summary'); e3=ev(rows(SRC/'E3b_cr02.jsonl'),'summary'); e3c=ev(rows(SRC/'E3c_cr02_idle_other.jsonl'),'summary'); e4=ev(rows(SRC/'E4_concurrency.jsonl'),'summary')
tb=rows(SRC/'F_tb_regression.jsonl'); fst=ev(rows(SRC/'A_final_state.jsonl'),'final_state')
res={
 'date':'2026-12-20','round':'DP-07B','device':EXPECT_DEV,'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,
 'bin_size':manifest['bin_size'],'bin_sha256':manifest['bin_sha256'],'elf_sha256':manifest['elf_sha256'],
 'source_base_commit':manifest['source_base_commit'],'patch':manifest['patch'],
 'acceptance_conclusion':'PASS（DP-07B 本轮真机验收通过）；待开发方更新文档/台账后关闭 CR-03/CR-04。',
 'stages':{
  'Host_Contract':'PASS：required 全部 RC=0，出现 PASS DP-07B SDK stall, local bidirectional progress and session change 与 PASS DP-07B 300/1200/2400 baud 4096 B, 8E2 deadline and 115200 restore；extra 全部 PASS。',
  'Build_Flash_Boot':'PASS：1.3-c0c212ba-dirty / 9a7f2504c；BIN 1,184,336 B；较 R2 BIN +336 B、Flash Code +324 B、Flash Data +16 B、DRAM/BSS +264 B、IRAM 0、总镜像 +340 B、无新增任务；app-only 0x10000 保留 NVS，启动版本/ELF/MQTT 正常；既有 core dump 26272 B 未清空。',
  'Sender_stack':'发送任务 mqtt_dp_flush 复用既有 2560 B 栈未变，无新增任务；diag stack-watch 表不含该任务，无法读取其高水位；末次启动记录 mqtt_task 最小余量 772 B，无栈溢出/panic。',
  'CR03_host':'PASS：Host 独立 pthread 暂停 SDK 入队，放行前 BLE→UART1 与 UART1→BLE 已完成，覆盖断线淘汰/失效通知/异步失败/重复扇出。',
  'CR03_device':'PARTIAL_COVERAGE：无法在授权测试环境确定性冻结真实 SDK 内部锁；Host 故障注入 PASS。真机以 6/1/0 路由、MQTT 上行压力下验证局部路径：2/2 轮 BLE→UART1 128B 与 UART1→BLE 256B 在 MQTT 3328B 上行未完成前完成，BLE/MQTT 3328B 流逐字节一致。首轮 8192B 连续压力超过入口4KB容量触发 queue full 2552B（容量观察/测试设计超载，后续 3072B 压力通过）。',
  'CR04_low_baud':'PASS：300/1200/2400/115200 8N1 各 4096 B MQTT→UART1 逐字节一致，耗时 137.229/35.199/17.813/1.015 s，均 saved/active 匹配；每档 pipe[0] tx=4096、drop=0、busy_timeout=0、pipe[2] rx=4096；恢复 115200 8N1。',
  'R2_regression':'PASS：UART1→BLE 3组×10轮 30/30，rx/tx=122880、overrun/drop/busy_timeout=0；CR-01/02 全部 3/3（含空闲首条128B、仅改其他来源728B、突发切换、快速切回）；paced UART1→BLE/MQTT 4096B 各10/10；F05/F06 各3/3。',
  'E01_concurrency':'PASS：E01A/E01B 各50轮、各90,000B 零失败；管理命令各10/10，最大 771.4/756.1 ms；路由恢复2/5/2。',
  'TB_regression':'PASS：恢复 TB 后 device.info/config.get/uart.runtime 平台包装均 HTTP 200、内部 id 原样回显、串口响应 topic suffix 26/27/28；实时 shared attr data 96B 精确转发至 BLE，清理后共享属性空。',
  'FinalRestore':'PASS：TB selfhost 21883 connected，UART 115200 8N1 saved/active，路由2/5/2，网络基线一致，共享属性空，无重启，telemetry 1.3 s，overall_ok=true。'
 },
 'low_baud_results':[{'baud':r.get('baud'),'ok':r.get('ok'),'elapsed_s':r.get('elapsed_s'),'theory_s':r.get('theory_s'),'got_len':r.get('got_len'),'first_diff':r.get('first_diff'),'tail_uart':r.get('tail_uart'),'extra_ble':r.get('extra_ble'),'extra_up':r.get('extra_up'),'stats_ok':r.get('stats_ok'),'pipe_delta':r.get('pipe_delta')} for r in low_rounds],
 'priority_u2b':{'ok':pri.get('overall_ok'),'stats':pri.get('stats'),'rounds':pri.get('rounds'),'groups':pri.get('groups')},
 'cr03_local_trials':[{'trial':r.get('trial'),'ok':r.get('ok'),'b2u_elapsed_ms':r.get('b2u_elapsed_ms'),'u2b_elapsed_ms':r.get('u2b_elapsed_ms'),'mqtt_elapsed_ms':r.get('mqtt_elapsed_ms'),'mqtt_bytes_at_local_done':r.get('mqtt_bytes_at_local_done'),'expected_len':r.get('expected_len'),'ble_ok':r.get('ble_ok'),'uart_ok':r.get('uart_ok'),'mqtt_ok':r.get('mqtt_ok')} for r in cr03_trials],
 'f05_f06':{'ok':e1.get('overall_ok'),'results':{k:v.get('ok') if isinstance(v,dict) else v for k,v in (e1.get('results') or {}).items()}},
 'cr01':e2.get('results'),'cr02':e3.get('results'),'cr02_idle_other':{'overall_ok':e3c.get('overall_ok'),'idle':e3c.get('idle'),'other':e3c.get('other')},
 'e01':{'overall_ok':e4.get('overall_ok'),'failures':e4.get('failures'),'E01A':e4.get('results',{}).get('E01A'),'E01B':e4.get('results',{}).get('E01B')},
 'stats':{'final_boot_pipe':ss.get('last_boot_pipe_snapshots'),'final_boot_puback_last':ss.get('last_boot_puback_stats_last',[])[-1] if ss.get('last_boot_puback_stats_last') else None,
          'dp_enq_bytes':(ss.get('last_boot_puback_stats_last') or [{}])[-1].get('dp_enq_bytes'),'dp_fail_bytes':(ss.get('last_boot_puback_stats_last') or [{}])[-1].get('dp_fail_bytes')},
 'notes':[
  'CR-03 真机无法确定性冻结 SDK 内部锁；Host 故障注入已覆盖精确 stall/顺序/计数；真机 6/1/0 压力下本地双向转发先于 MQTT 完成。',
  'CR-03 首轮 8192B 连续输入超过 UART1 入口4KB缓冲，触发 queue full 10次/2552B（容量行为，符合持续过载可能丢弃的说明）；修正为 3072B 压力后 2/2 通过，原始记录保留。',
  'F05 BLE 切换首跑2/3看到切换后256B延迟到达；串口显示路由切换后设备无数据通知，属主机 BlueZ 队列延迟投递切换前通知；增加主机静默排空后 3/3 通过，原始记录保留。',
  'F06/CR01 中 early 字节同理为切换前已发送通知的主机排队；quiet 窗口旧字节均为0，新128B精确。',
  '低速四档改参各触发计划重启；恢复115200后所有后续回归在同一启动段完成；最后更新/恢复TB。',
  '串口总结：4次启动均为计划内低速改参重启；Guru/WDT/panic/notify failed/msys out/rate limited 均为0；queue full 只出现在首轮8192B超载测试；4次 tcp_read/MQTT socket_error 对应计划重启断开；相关早期测试累计 overrun=2552 仅来自该超载测试。',
  '启动存在既有 core dump 分区内容26272B（未清空分区）。'
 ],
 'restore':{'device_left_on':'tb_selfhost:21883','mqtt_ok':fst.get('mqtt_ok'),'uart_ok':fst.get('uart_ok'),'uart_runtime_ok':fst.get('uart_runtime_ok'),'routes':fst.get('datapipe',{}).get('saved'),'routes_ok':fst.get('routes_ok'),'network_match_baseline':fst.get('network_match_baseline'),'shared_attrs_empty':fst.get('shared_attrs_empty'),'no_reboot':fst.get('no_reboot'),'tb_latest_age_s':fst.get('tb_latest_age_s'),'overall_ok':fst.get('overall_ok')},
 'result_flags':{'Host_Contract':'PASS','Build':'PASS','CR03_Device':'PASS_WITH_HOST_LOCK_COVERAGE','CR04_Low_Baud':'PASS','R2':'PASS','F05_F06':'PASS','E01':'PASS','TB_RPC_ATTR':'PASS','FinalRestore':'PASS'}
}
jd(OUT/'result_summary.json',res)
readme=f'''# DP-07B 真机验收证据包（脱敏）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`
- 部署镜像：`1.3-c0c212ba-dirty` / `build_sha 9a7f2504c` / BIN 1,184,336 B / SHA-256 `dc9d6f12…`
- 源码：干净 `c0c212ba9c62131ef9e0b5809cd3f24324649830` + `DP-07B-on-c0c212ba.patch`；原工作区/PR #13/生产源码/文档未改
- 说明：本目录为 DP-07B 脱敏证据；不含凭据、token、设备 MAC、SSID、STA IP、网关、NVS 或固件镜像。

## 结论：**PASS**

| 项目 | 结果 | 摘要 |
|---|---|---|
| Host/Contract | **PASS** | required/extra 全部 RC=0；出现 `PASS DP-07B SDK stall, local bidirectional progress and session change` 与 `PASS DP-07B 300/1200/2400 baud 4096 B, 8E2 deadline and 115200 restore` |
| 构建/资源 | **PASS** | BIN 1,184,336 B；较 R2 +336 B；Flash Code +324 B、Flash Data +16 B、DRAM +264 B、IRAM 0、无新增任务；发送任务 2560 B 栈未变 |
| **CR-03** | **PASS（Host 精确 stall + 真机压力覆盖）** | Host 独立 pthread 冻结 SDK 入队，放行前本地双向路径完成；真机 6/1/0 路由、MQTT 3328 B 上行压力下 2/2 轮 BLE→UART1 128 B 与 UART1→BLE 256 B 均先于 MQTT 完成，流逐字节一致。首轮 8192 B 超入口容量丢弃 2552 B 记录为超载观察 |
| **CR-04 低速串口** | **PASS** | 300/1200/2400/115200 8N1 MQTT→UART1 4096 B 全精确；耗时 137.229/35.199/17.813/1.015 s；每档 UART1 `tx=4096 drop=0 busy_timeout=0`；恢复 115200 |
| R2 优先项 | **PASS** | UART1→BLE 3 组×10 轮 30/30；`rx=122880 tx=122880 overrun=0 drop=0 busy_timeout=0`；MTU 256、45ms/0/420ms、32 通知(253+3 B) |
| CR-01/CR-02 | **PASS** | 取消/断链扇出 3/3；空闲首条128B、仅改其他来源728B、突发切换、快速切回均通过；paced UART1→BLE/MQTT 4096B 各 10/10；窗口 `rx=81920`、overrun/drop/busy_timeout=0 |
| F05/F06 | **PASS** | UART/BLE 切换各 3/3；断链与取消/重订阅各 3/3 |
| E01A/B | **PASS** | 各 50 轮、各 90,000 B 零失败；管理命令各 10/10（最大 771.4/756.1 ms） |
| ThingsBoard | **PASS** | 恢复 TB 后 `device.info`/`config.get`/`uart.runtime` 平台包装 HTTP 200、内部 id 原样、topic 后缀 26/27/28；实时 shared attr data 96 B 精确转发，清理后空 |
| 最终恢复 | **PASS** | TB `tb_selfhost:21883`、UART 115200 8N1、路由 2/5/2、网络一致、共享属性空、无重启、telemetry 1.3 s、`overall_ok=true` |

## 说明与限制
- 无法在授权环境确定性冻结真实 SDK 内部锁；Host 故障注入覆盖精确 stall/断线/失效通知/异步失败/重复扇出；真机覆盖 MQTT 上行压力下本地双向转发。
- 首轮 CR-03 8192 B 连续压力超过入口 4 KiB 容量触发 `queue full` 10 次/2552 B（符合持续过载可能丢弃说明）；改用 3072 B 压力后 2/2 通过；原始记录保留。
- F05 BLE 切换首跑 2/3 收到切换前设备已发送通知的 BlueZ 延迟投递；串口确认切换后无设备通知；增加主机静默排空后 3/3 通过；原始记录保留。
- 串口：Guru/WDT/panic/notify failed/msys out/rate limited 均 0；4 次 `tcp_read`/`MQTT_EVENT_ERROR` 为低速改参计划重启断链；末次启动 `dp_enq_bytes=124528 dp_fail_bytes=0`；diag stack-watch 不含 `mqtt_dp_flush`，仅记录 `mqtt_task` 最小余量 772 B，无栈溢出。
- 启动存在既有 core dump 分区内容 26,272 B（未清空分区）。

## 文件
`firmware_r9_manifest.json`、`port_probe.txt`、`phase_a_flash_write.txt`、`phase_a_boot_ok.txt`、`phase_a_pre_config.jsonl`、`phase_a_post_flash.jsonl`、`phase_0_host_required.log`、`phase_0_host_extra.log`、`phase_0_build_summary.txt`、`phase_0_size_new.log`、`phase_0_size_prev_dp07a_r2.log`、`phase_b_priority_u2b.jsonl`、`phase_c_low_baud.jsonl`、`phase_d_cr03_attempt1_overload.jsonl`、`phase_d_cr03_local.jsonl`、`phase_e_f05_f06_attempt1_host_queue.jsonl`、`phase_e_f05_f06.jsonl`、`phase_e_cr01.jsonl`、`phase_e_cr02.jsonl`、`phase_e_cr02_idle_other.jsonl`、`phase_e_e01_concurrency.jsonl`、`phase_f_tb_regression.jsonl`、`phase_f_final_state.jsonl`、`phase_serial_events.txt`、`phase_serial_summary.json`、`result_summary.json`、`SHA256SUMS`。
'''
(OUT/'README.md').write_text(readme,encoding='utf-8')
lines=[]
for p in sorted(OUT.iterdir()):
 if p.name=='SHA256SUMS' or not p.is_file(): continue
 lines.append(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}')
(OUT/'SHA256SUMS').write_text('\n'.join(lines)+'\n')
print('BUNDLE_BUILT',len(lines),'files; flags',res['result_flags'])
