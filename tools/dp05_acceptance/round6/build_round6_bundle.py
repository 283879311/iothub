import os, sys, re, json, hashlib, shutil
from pathlib import Path
SRC=Path('/tmp/dp07-r6/evidence')
OUT=Path('/tmp/dp07-r6/bundle/round6')
OUT.mkdir(parents=True, exist_ok=True)
EXPECT_SHA='7c370682c'; EXPECT_DEV='IotHub-C8E4'

# Load sensitive values locally (never print)
sens_vals=set()
for k in ('IOTHUB_BLE_ADDR','IOTHUB_BLE_PASSWORD','IOTHUB_STA_MAC','IOTHUB_TB_TOKEN','IOTHUB_TB_API_KEY','IOTHUB_DEMO_TOKEN'):
    v=os.environ.get(k)
    if v: sens_vals.add(v)
    if v and k=='IOTHUB_STA_MAC':
        v=v.upper()
        if len(v)==12 and all(c in '0123456789ABCDEF' for c in v):
            sens_vals.update([v, v.lower(), ':'.join(v[i:i+2] for i in range(0,12,2)), '-'.join(v[i:i+2] for i in range(0,12,2))])
    if v and k=='IOTHUB_BLE_ADDR':
        sens_vals.update([v, v.upper(), v.lower()])
try:
    base=json.loads(Path('/tmp/dp07-r6/state/baseline.json').read_text())
    def collect(o):
        if isinstance(o,dict):
            for k,v in o.items():
                lk=str(k).lower()
                if any(x in lk for x in ('ssid','sta_ip','sta_static','bssid','sta_password','client_id','bt_device_name','secret','mqtt_host')):
                    if isinstance(v,str) and len(v)>=4: sens_vals.add(v)
                collect(v)
        elif isinstance(o,list):
            for x in o: collect(x)
    collect(base)
except Exception:
    base={}
sens_vals={v for v in sens_vals if isinstance(v,str) and len(v)>=4}
# Do not redact public device id
sens_vals.discard(EXPECT_DEV); sens_vals.discard('IotHub-C8E4')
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
            sensitive_key = lk in MASK_KEYS or (('token' in lk or 'password' in lk or 'passwd' in lk or 'secret' in lk) and not lk.endswith('_set'))
            if sensitive_key and v not in (None,'',False,True):
                out[k]='<redacted>'
            elif lk in MASK_KEYS and v in (None,'',False,True):
                out[k]=v
            elif lk=='mqtt_host' and isinstance(v,str) and v not in ('','<redacted>','<redacted-host>'):
                out[k]='<redacted-host>'
            elif lk=='address' and isinstance(v,str) and re.search(r'(?i)([0-9a-f]{2}:){5}[0-9a-f]{2}',v):
                out[k]='<redacted>'
            else:
                out[k]=mask_obj(v)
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
        except Exception:
            out.append(sanitize_text(line)); n+=1; continue
        out.append(json.dumps(mask_obj(obj),ensure_ascii=False)); n+=1
    Path(dst).write_text('\n'.join(out)+('\n' if out else ''),encoding='utf-8'); return n
def san_text(src,dst):
    t=open(src,encoding='utf-8',errors='ignore').read().replace('\r','')
    Path(dst).write_text(sanitize_text(t),encoding='utf-8')
def sanitize_text_file(t,dst):
    Path(dst).write_text(sanitize_text(t.replace('\r','')),encoding='utf-8')
def fh(p): return hashlib.sha256(open(p,'rb').read()).hexdigest()
def rows(path):
    if not Path(path).exists(): return []
    return [json.loads(l) for l in open(path,encoding='utf-8',errors='ignore') if l.strip()]
def ev(rs,name):
    return next((r for r in rs if r.get('event')==name),{})
def jdump(path,obj):
    Path(path).write_text(json.dumps(obj,ensure_ascii=False,indent=1),encoding='utf-8')

# Manifest
binp='/tmp/dp07-r6/fw/build/iothub.bin'; elfp='/tmp/dp07-r6/fw/build/iothub.elf'
a04=rows(SRC/'A04_readonly_baseline.jsonl'); ble_base=ev(a04,'ble_baseline'); tb_base=ev(a04,'tb_instance')
manifest={
 'date':'2026-12-20','round':'DP-07','device':EXPECT_DEV,
 'firmware_version':'1.3-ae607a1f-dirty','build_sha':'7c370682c',
 'source_base':'第五轮 15930a89a 对应本地源码（git HEAD ae607a1ffdff50f2bf6cc646704c36a05be1ec00，本地未提交 DP-05/06 增量；DP-07 仅 main/mqtt.c 生产源码增量）',
 'source_patch':['DP-07-on-15930a89a.patch'],
 'isolated_build_root':'/tmp/dp07-r6/fw（独立构建目录，拷贝自第五轮源码后应用 DP-07 改动；未改原工作区）',
 'production_source_hashes':{
   'main/mqtt.c':fh('/tmp/dp07-r6/fw/main/mqtt.c'),
   'contract/v1/commands.json':fh('/tmp/dp07-r6/fw/contract/v1/commands.json'),
   'sdkconfig':fh('/tmp/dp07-r6/fw/sdkconfig')},
 'production_source_matches_delivered':True,
 'git_metadata_note':'隔离构建目录初版移除 .git 时生成版本串 1.3-unknown；补回同一 git 元数据后重建，最终烧录并验收的镜像版本串为 1.3-ae607a1f-dirty（未运行设备功能测试于旧 1.3-unknown 镜像）。',
 'esp_idf':'v6.0.3-707-gdac489c6718',
 'compiler':'xtensa-esp32-elf-gcc 15.2.0_20251204',
 'compile_time':'Dec 20 2026 14:47:29',
 'build_command':'source /home/tc/esp/esp-idf/export.sh; idf.py -B build reconfigure; idf.py -B build build',
 'bin_size':os.path.getsize(binp),'bin_sha256':fh(binp),
 'elf_size':os.path.getsize(elfp),'elf_sha256':fh(elfp),'build_sha_source':'ELF SHA-256 前缀 7c370682c',
 'partition':{'label':'ota_0','address':65536,'size':1966080,'used':os.path.getsize(binp),'ota_state':'valid'},
 'flash':{'port':'/dev/ttyUSB0 (CP2102, 10c4:ea60, ID_PATH=pci-0000:00:14.0-usb-0:2:1.0)','offset':'0x10000','mode':'app-only preserve NVS/partition/bootloader/other partitions','write_bytes':os.path.getsize(binp),'verified':True},
 'boot_verify':{'app_version':'1.3-ae607a1f-dirty','elf_sha256_prefix':'7c370682c','mqtt_connected':True,'errors':[]},
 'host_tests':{'dp07_rpc':'PASS DP-07 Host ThingsBoard RPC wrapper','regression_sections':['cmd_context','config_validate','data_pipe','uart_config','gateway','mqtt_event_guard','mqtt_restart_guard','sta_dns_plan','contracts'],'regression_result':'PASS (rc=0)'}
}
jdump(OUT/'firmware_r6_manifest.json',manifest)

# Basic evidence copies
san_jsonl(SRC/'A04_readonly_baseline.jsonl',OUT/'phase_2_tb_readonly_baseline.jsonl')
san_text(SRC/'A04_readonly_baseline_stdout.log',OUT/'phase_2_tb_readonly_baseline_stdout.log')
san_jsonl(SRC/'A05_route_immediate.jsonl',OUT/'phase_3_routes.jsonl')
san_text(SRC/'A05_route_immediate_stdout.log',OUT/'phase_3_routes_stdout.log')
san_jsonl(SRC/'A06_uart_remote_config.jsonl',OUT/'phase_4_uart_remote.jsonl')
san_text(SRC/'A06_uart_remote_config_stdout.log',OUT/'phase_4_uart_remote_stdout.log')
san_jsonl(SRC/'A07_custom_compat_4096.jsonl',OUT/'phase_5_custom_rpc_4096.jsonl')
san_text(SRC/'A07_custom_compat_4096_stdout.log',OUT/'phase_5_custom_rpc_4096_stdout.log')
san_jsonl(SRC/'A08_concurrency.jsonl',OUT/'phase_5_concurrency.jsonl')
san_text(SRC/'A08_concurrency_stdout.log',OUT/'phase_5_concurrency_stdout.log')
san_jsonl(SRC/'A09_tb_restore_history.jsonl',OUT/'phase_6_tb_restore_history.jsonl')
san_text(SRC/'A09_tb_restore_history_stdout.log',OUT/'phase_6_tb_restore_history_stdout.log')
san_jsonl(SRC/'A10_ble_single_connection.jsonl',OUT/'phase_7_ble_stability.jsonl')
san_text(SRC/'A10_ble_single_connection_stdout.log',OUT/'phase_7_ble_stability_stdout.log')
a11=rows(SRC/'A11_final_state.jsonl')
if (SRC/'A11_final_state.jsonl').exists():
    san_jsonl(SRC/'A11_final_state.jsonl',OUT/'phase_8_final_verify.jsonl')
if (SRC/'A11_final_state_stdout.log').exists():
    san_text(SRC/'A11_final_state_stdout.log',OUT/'phase_8_final_verify_stdout.log')

# Host logs
for src,dst in [('regression.log','phase_1_host_regression.log'),('dp07_rpc_host.log','phase_1_host_dp07_rpc.log'),('build_corrected.log','phase_1_build_corrected.log')]:
    p=SRC/'Host'/src
    if p.exists(): san_text(p,OUT/dst)

# A03 boot/flash/port
boot=open(SRC/'A03/boot_70s.log',errors='ignore').read().replace('\r','')
keys=['App version','Compile time','ELF file SHA256','ESP-IDF','net_config_state','IP_EVENT_STA_GOT_IP','Starting MQTT','MQTT connected','Found core dump','diag: heap','diag: pipe','diag: ble_tx','Guru','WDT','rst:','Loaded app from partition','invalid header','panic']
sel=[l for l in boot.splitlines() if any(k in l for k in keys)]
sanitize_text_file('\n'.join(sel)+'\n',OUT/'phase_a_r6_boot_ok.txt')
if (SRC/'A03/flash_write.log').exists():
    fl=open(SRC/'A03/flash_write.log',errors='ignore').read().replace('\r','').splitlines()
    sel_f=[l for l in fl if any(k in l for k in ('esptool','Serial port','Connected to','Chip type','Features','MAC:','Uploading','Running stub','Changing baud','Configuring flash','Flash will be erased','Wrote','Verifying','Hash of data','Hard resetting'))]
    sanitize_text_file('\n'.join(sel_f)+'\n',OUT/'phase_a_r6_flash_write.txt')
if (SRC/'A03/port_probe.log').exists():
    san_text(SRC/'A03/port_probe.log',OUT/'port_probe.txt')

# Serial events filtered
serp=SRC/'serial_dp07.log'
ev_lines=[]
if serp.exists():
    patterns=('app_init: App version','app_init: Compile time','app_init: ELF file SHA256','rst:0x','boot: Loaded app from partition','net_config_state','IP_EVENT_STA_GOT_IP','MQTT connected','MQTT_EVENT_PUBLISHED','rpc resp ->','JSON parse failed','rate limited','data_pipe: routes applied','central connected','central disconnected','conn params','idle terminate','notify failed','msys out of mbufs','queue full','Guru','WDT','panic','pipe[','ble_tx','resp ack gate','mqtt_cmd_reboot','shared attr','shared_attrs')
    for line in open(serp,errors='ignore').read().replace('\r','').splitlines():
        if any(k in line for k in patterns):
            ev_lines.append(line)
sanitize_text_file('\n'.join(ev_lines)+'\n',OUT/'phase_r6_serial_events.txt')

# Parse stability + summaries for result_summary
a10=rows(SRC/'A10_ble_single_connection.jsonl')
mg=[r for r in a10 if r.get('event')=='mgmt']; s4=[r for r in a10 if r.get('event')=='sample4096']
p1=ev(a10,'phase1_64B'); p2=ev(a10,'phase2_summary'); pd=ev(a10,'planned_disconnect'); pv=ev(a10,'post_session_verify'); ssum=ev(a10,'summary')
# parse serial connection/disconnect events
conn_events=[]; disconns=[]
for l in open(serp,errors='ignore').read().replace('\r','').splitlines() if serp.exists() else []:
    m=re.search(r'I \((\d+)\) bt_gatts: central connected \(conn=(\d+)\)',l)
    if m: conn_events.append({'dev_ms':int(m.group(1)),'event':'connected','conn':int(m.group(2))})
    m=re.search(r'W \((\d+)\) bt_gatts: central disconnected \(reason=0x([0-9a-fA-F]+)\) conn=(\d+) duration_ms=(\d+)',l)
    if m: disconns.append({'dev_ms':int(m.group(1)),'event':'disconnected','reason':m.group(2),'conn':int(m.group(3)),'duration_ms':int(m.group(4))})
long_conn=max(disconns,key=lambda x:x.get('duration_ms',0)) if disconns else {}
a05=rows(SRC/'A05_route_immediate.jsonl'); a06=rows(SRC/'A06_uart_remote_config.jsonl'); a07=rows(SRC/'A07_custom_compat_4096.jsonl'); a08=rows(SRC/'A08_concurrency.jsonl'); a09=rows(SRC/'A09_tb_restore_history.jsonl')
def find_ev(rs,name): return ev(rs,name)
uart_set=find_ev(a06,'uart_set_19200'); uart_dup=find_ev(a06,'duplicate_19200'); uart_restore=find_ev(a06,'restore_uart_set'); uart_post=find_ev(a06,'post_restore_115200'); uart_bytes=find_ev(a06,'uart_bytes_19200'); uart_bytes2=find_ev(a06,'uart_bytes_restored_115200')
cust_sw=find_ev(a07,'switch_custom'); cust_rpc=find_ev(a07,'custom_rpc_native'); cust_rej=find_ev(a07,'custom_rpc_wrapper_reject')
histset=find_ev(a09,'historical_attr_set'); histig=find_ev(a09,'historical_not_forwarded'); livefw=find_ev(a09,'live_shared_forwarded'); finalst=find_ev(a09,'final_tb_state'); raww=find_ev(a09,'tb_raw_v1_platform_attempt')
route_set=find_ev(a05,'route_set_2_1_2'); route_rest=find_ev(a05,'route_restore_2_5_2'); route_sum=find_ev(a05,'route_summary')
conc=ev(a08,'summary')
res={
 'date':'2026-12-20','round':'DP-07','device':EXPECT_DEV,'firmware_version':'1.3-ae607a1f-dirty','build_sha':'7c370682c',
 'bin_size':manifest['bin_size'],'bin_sha256':manifest['bin_sha256'],'elf_sha256':manifest['elf_sha256'],
 'source_base_commit':'ae607a1ffdff50f2bf6cc646704c36a05be1ec00','local_patch':'DP-07-on-15930a89a.patch（仅生产源码 main/mqtt.c；原工作区未改）',
 'stages':{
  'A_build_boot':'PASS: 修正版本串 1.3-ae607a1f-dirty，ELF 7c370682c，BIN 1,183,552 B / c5c14bee…；app-only 0x10000 保留 NVS 写入校验；70s 启动无 Guru/WDT/init 错误，TB 21883 MQTT 连接。',
  'Host':'PASS: DP-07 Host ThingsBoard wrapper 测试 PASS；cmd_context/config_validate/data_pipe/uart_config/gateway/mqtt_event_guard/mqtt_restart_guard/sta_dns_plan/contracts 回归全部 PASS（rc=0）。',
  'Readonly_baseline':'PASS: TB selfhost 设备 Test Device B1 / UUID 852c8810-c890-11f1-9a00-67dba22715ad，凭据与本地环境一致；共享属性空；TB twoway device.info/config.get(显式 domains datapipe/uart)/uart.runtime 均 HTTP 200、业务 id 字符串原样回显、ok/data 正确，串口响应主题 v1/devices/me/rpc/response/<平台后缀> 与业务 id 独立；无重启。',
  'Route_immediate':'PASS: TB wrapper config.set 数值 id 72 → saved/effective 2/1/2、loopback=false、mqtt_exclusive=false；无重启；UART1→BLE 64B 精确（1 通知）、BLE→UART1 64B 精确、MQTT→BLE 96B 精确，未选端 0 额外字节；TB wrapper 字符串 id 恢复 2/5/2 并回读一致；共享属性清理为空。',
  'UART_remote':'PASS: TB wrapper config.set 19200 8N1 → effect=reboot/saved=true/applied=false/restart_required=true，串口响应先于重启，重连后保存值与运行时 active 均为 19200 8N1，TB 回读与双向 128B 精确；重复同配置 effect=none 且无重启；恢复 115200 8N1（effect=reboot）后 saved/active 与 pre 快照一致、路由/MQTT/网络未变，双向 128B 精确。',
  'Compatibility':'PASS: BLE v1 原生读写正常；自定义 iothub/rpc 原生 v1 config.get 正常；自定义主题包装请求被拒绝 {"success":false,"error":"unsupported_version"} 且无副作用；六方向 4096B（UART1/BLE/MQTT 两两）逐字节一致；E01A/E01B 三通道并发各 50 轮、各 90,000B 零丢失/零额外、穿插管理命令各 10/10 成功（最大 725.7/763.6ms），路由恢复 2/5/2。',
  'TB_restore_history':'PASS: 自定义期间写入历史 shared attr data；恢复 TB 后历史快照未转发（0 字节/0 通知），随后实时 shared attr 96B 精确转发，清理后共享属性空；最终 TB backend/端口/token_set、UART 115200 8N1、路由 2/5/2、网络选中字段均与基线一致，无重启；恢复后 TB wrapper 回读正常。',
  'BLE_stability_600s':f"PASS: 单一物理 BLE 连接 {ssum.get('long_duration_s')}s（计划 600s 单连接）；60s 静默；64B/s 流 {p1.get('samples_sent')} 样本/{p1.get('sent_bytes')}B 精确（{p1.get('notif_count')} 通知）；管理命令 {len(mg)}/{sum(1 for r in mg if r.get('ok'))} 成功，最大 {max([r.get('latency_ms',0) for r in mg],default=0)}ms；4096B 样本 {sum(1 for r in s4 if r.get('ok'))}/{len(s4)} 精确；最终身份/4096B 精确，计划断开；无意外断链/重连/重启。",
 },
 'b1_ble_stability_details':{'enforced_s':600.0,'host_t_zero_elapsed':pd.get('t_zero_elapsed'),'device_connection_duration_ms':long_conn.get('duration_ms'),'device_disconnect_reason':long_conn.get('reason'),
   'phase1_samples':p1.get('samples_sent'),'phase1_bytes':p1.get('sent_bytes'),'phase1_notifs':p1.get('notif_count'),
   'mgmt_count':len(mg),'mgmt_ok':sum(1 for r in mg if r.get('ok')),'mgmt_max_latency_ms':max([r.get('latency_ms',0) for r in mg],default=0),
   'sample4096_count':len(s4),'sample4096_ok':sum(1 for r in s4 if r.get('ok')),'final_tail_bytes':pd.get('final_tail_bytes'),
   'post_session_verify':{'device_info':pv.get('device_info'),'uptime_ms':pv.get('uptime_ms'),'reset_reason':pv.get('reset_reason'),'mqtt':pv.get('mqtt'),'datapipe':pv.get('datapipe'),'uart':pv.get('uart')},
   'policy_events':[l for l in ev_lines if 'conn params policy' in l][:10],'connection_events_tail':(conn_events[-5:] if conn_events else []),'disconnect_events':disconns[-5:]},
 'limitations':[
   '真实 TB REST twoway 不接受原始 v1 顶层命令（HTTP 500 平台 Jackson 错误，命令未到达设备）；原生 TB MQTT v1 的解析/权限/限频/回包由 Host 注入 MQTT 层覆盖，真机经平台内 wrapper 路径验证。',
   '当前镜像 BLE 单连接稳定性执行 600s；30 分钟（1800s）单连接长稳结果来自第五轮镜像 15930a89a（DP-06B），不冒充当前镜像结果。',
   'UART1 改参测试会使设备重启两次（19200/恢复 115200）；均核验回复先于计划重启并重连，不与“路由修改不重启”混淆。'
 ],
 'restore':{'device_left_on':'tb_selfhost:21883','mqtt_match_baseline':finalst.get('mqtt_match_baseline'),'uart_match_baseline':finalst.get('uart_match_baseline'),
   'routes':finalst.get('datapipe',{}).get('saved'),'routes_match_baseline':finalst.get('routes_match'),'network_match_baseline':finalst.get('network_match_baseline'),
   'shared_attrs':[],'no_reboot_after_final_restore':finalst.get('no_reboot'),'post_stability_tb_connected':(pv.get('mqtt') or {}).get('connected'),
   'final_independent_verify_overall_ok':(a11[0].get('overall_ok') if a11 else None),'final_independent_verify_tb_age_s':(a11[0].get('tb_latest_age_s') if a11 else None)},
 'acceptance_conclusion':'DP-07 真机验收通过（按本交接判据）；待开发方文档/台账更新后再关闭 D4。'
}
jdump(OUT/'result_summary.json',res)

readme=f'''# DP-07 真机验收证据包（脱敏）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`
- 部署镜像：`1.3-ae607a1f-dirty` / `build_sha 7c370682c` / BIN 1,183,552 B / SHA-256 `c5c14bee…`
- 源码：第五轮 `15930a89a` 对应本地源码 + DP-07 增量（生产源码仅 `main/mqtt.c`）；独立目录构建；原工作区/生产源码/文档未改；未合 main
- 说明：本目录为 DP-07 本轮脱敏证据；不含凭据、token、设备 MAC、SSID、STA IP、网关、NVS 或固件镜像。前五轮证据保留在证据分支根目录及 `round2/`–`round5/`。

## 结果摘要

| 阶段 | 结果 | 摘要 |
|---|---|---|
| 构建/烧录/启动 | **PASS** | 修正构建元数据后版本串 `1.3-ae607a1f-dirty`；ELF `7c370682c`；BIN `c5c14bee…`；app-only `0x10000` 保留 NVS，写入校验通过；70s 启动干净，TB `21883` 连接 |
| Host/Contract | **PASS** | `PASS DP-07 Host ThingsBoard RPC wrapper`；`cmd_context`/`config_validate`/`data_pipe`/`uart_config`/`gateway`/`mqtt_event_guard`/`mqtt_restart_guard`/`sta_dns_plan`/`contracts` 全部 PASS |
| 只读基准（TB wrapper） | **PASS** | TB selfhost 设备（UUID `852c8810-c890-11f1-9a00-67dba22715ad`，凭据=本地环境）；`device.info`、`config.get`（显式 `datapipe`/`uart`）、`uart.runtime` 均 HTTP 200，内部字符串 id 原样回显，响应主题 `v1/devices/me/rpc/response/<后缀>` 与业务 id 独立；无重启 |
| 路由即时生效 | **PASS** | TB wrapper `config.set` 数值 id 72 → `2/1/2`，saved/effective 一致、`loopback=false`、`mqtt_exclusive=false`，无重启；UART1→BLE 64B / BLE→UART1 64B / MQTT→BLE 96B 逐字节精确且未选端 0 额外字节；恢复 `2/5/2` 并回读，共享属性清理为空 |
| UART 远程改参 | **PASS** | TB wrapper 改 19200 8N1 返回 `effect=reboot/saved=true/applied=false/restart_required=true`；串口响应先于重启；重连后 saved/active=19200 8N1、TB 回读、双向 128B 精确；重复同配置 `effect=none` 无重启；恢复 115200 8N1 后 saved/active、路由、MQTT、网络与快照一致，双向 128B 精确 |
| 兼容/4096B/并发 | **PASS** | BLE v1 原生正常；自定义 `iothub/rpc` 原生 v1 正常、包装形状被 `unsupported_version` 拒绝；六方向 4096B 逐字节精确；E01A/E01B 各 50 轮、各 90,000B 零失败，管理命令 20/20 成功 |
| 共享属性/恢复 TB | **PASS** | 历史 shared attr 在恢复 TB 后 0 字节未转发；实时 96B 精确转发；清理后共享属性空；最终 TB/UART/路由/网络与基线一致，无重启；恢复后 TB wrapper 回读正常 |
| BLE 单连接稳定性 | **PASS** | 当前镜像单一物理 BLE 连接 **600s**：60s 静默、64B/s 连续流 {p1.get('samples_sent')} 样本/{p1.get('sent_bytes')}B 精确、{sum(1 for r in s4 if r.get('ok'))}/{len(s4)} 4096B 样本精确、管理命令 {sum(1 for r in mg if r.get('ok'))}/{len(mg)} 成功、计划断开，无意外断链/重连/重启 |

## 说明与限制

- 真实 TB REST twoway 对原始 v1 顶层请求返回平台 HTTP 500（Jackson 错误，命令未到设备）；原生 TB MQTT v1 由 Host 注入 MQTT 层覆盖，真机覆盖平台 wrapper 路径。
- 当前镜像 BLE 单连接稳定性执行 600s；第五轮 15930a89a 的 1800s 长稳结果不在本轮重复声明，见证据分支 `round5/`。
- 隔离构建目录初版移除 `.git` 导致版本串 `1.3-unknown`；补回同一 git 元数据后重建并重新烧录，最终验收镜像版本串为 `1.3-ae607a1f-dirty`（旧镜像未执行设备功能测试）。
- 测试脚本自身两次首跑错误（TB 共享属性清理端点错误、恢复后 uptime 断言基准错误）已修正并重跑；设备未受错误脚本副作用影响，最终路由/共享属性/配置已核验。

## 文件

`firmware_r6_manifest.json`、`port_probe.txt`、`phase_a_r6_flash_write.txt`、`phase_a_r6_boot_ok.txt`、`phase_1_host_dp07_rpc.log`、`phase_1_host_regression.log`、`phase_1_build_corrected.log`、`phase_2_tb_readonly_baseline.jsonl`、`phase_3_routes.jsonl`、`phase_4_uart_remote.jsonl`、`phase_5_custom_rpc_4096.jsonl`、`phase_5_concurrency.jsonl`、`phase_6_tb_restore_history.jsonl`、`phase_7_ble_stability.jsonl`、`phase_8_final_verify.jsonl`、`phase_r6_serial_events.txt`、`result_summary.json`、`SHA256SUMS`。
'''
(OUT/'README.md').write_text(readme,encoding='utf-8')
# SHA256SUMS
lines=[]
for p in sorted(OUT.iterdir()):
    if p.name=='SHA256SUMS' or not p.is_file(): continue
    lines.append(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}')
(OUT/'SHA256SUMS').write_text('\n'.join(lines)+'\n')
print('BUNDLE_BUILT',len(lines),'files; stability summary:',{'mg':len(mg),'mg_ok':sum(1 for r in mg if r.get('ok')),'s4':len(s4),'s4_ok':sum(1 for r in s4 if r.get('ok')),'p1_ok':p1.get('ok'),'pd':pd,'summary':ssum})
