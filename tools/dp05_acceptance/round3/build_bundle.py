import os,sys,re,json,hashlib,shutil
from pathlib import Path
sys.path.insert(0,'/tmp/dp05-r3')
from r3lib import parse_pipe_lines, parse_puback_lines
SRC=Path('/tmp/dp05-r3/evidence')
OUT=Path('/tmp/dp05-r3/bundle/round3')
OUT.mkdir(parents=True,exist_ok=True)
SENS=[(re.compile(r'iothub-[0-9A-Fa-f]{12}'),'iothub-<redacted-mac>'),
      (re.compile(r'(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b'),'<redacted-mac>'),
      (re.compile(r'\b192\.168\.\d{1,3}\.\d{1,3}\b'),'<redacted-lan-ip>')]
MASK_KEYS={'token','mqtt_token','password','passwd','secret','sta_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','bssid','mac','client_id','bt_device_name'}
def mask_json(o):
    if isinstance(o,dict):
        out={}
        for k,v in o.items():
            lk=str(k).lower()
            if lk in MASK_KEYS and isinstance(v,(str,int)) and not isinstance(v,bool) and v not in ('',None):
                out[k]='<redacted>'
            elif lk in ('mqtt_host','sta_ssid','sta_ip','client_id') and isinstance(v,str) and v not in ('',None,'<redacted>'):
                out[k]='<redacted>'
            else:
                out[k]=mask_json(v)
        return out
    if isinstance(o,list): return [mask_json(x) for x in o]
    return o
def sanitize_text(t):
    for rx,rep in SENS: t=rx.sub(rep,t)
    return t
def san_jsonl(src,dst,transform=None,filter_fn=None):
    out=[]
    for line in open(src,encoding='utf-8',errors='ignore'):
        line=line.strip()
        if not line: continue
        try: obj=json.loads(line)
        except Exception:
            out.append(sanitize_text(line)); continue
        if filter_fn and not filter_fn(obj): continue
        obj=mask_json(obj)
        if transform: obj=transform(obj)
        out.append(json.dumps(obj,ensure_ascii=False))
    Path(dst).write_text('\n'.join(out)+('\n' if out else ''),encoding='utf-8')
    return len(out)
def san_text(src,dst):
    t=open(src,encoding='utf-8',errors='ignore').read().replace('\r','')
    Path(dst).write_text(sanitize_text(t),encoding='utf-8')

# manifest
binpath='/tmp/dp05ab-20261220/firmware/build/iothub.bin'
elfpath='/tmp/dp05ab-20261220/firmware/build/iothub.elf'
import hashlib
def fhash(p): return hashlib.sha256(open(p,'rb').read()).hexdigest()
manifest={
 'device':'IotHub-C8E4',
 'firmware_version':'1.3-ae607a1f-dirty',
 'build_sha':'350f3752c',
 'source_base_commit':'ae607a1ffdff50f2bf6cc646704c36a05be1ec00',
 'source_local_patch':'DP-05AB-ae607a1f.patch (uncommitted local patch; production tree/base commit unchanged)',
 'local_build_root':'/tmp/dp05ab-20261220/firmware',
 'bin_size':os.path.getsize(binpath),
 'bin_sha256':fhash(binpath),
 'elf_sha256':fhash(elfpath),
 'esp_idf':'v6.0.3-707-gdac489c6718',
 'compile_time':'Dec 20 2026 08:41:18',
 'flash_port':'/dev/ttyUSB0 (CP2102, 10c4:ea60)',
 'flash_offset':'0x10000',
 'flash_mode':'app-only, preserve NVS/partition/bootloader/other partitions',
 'partition_before':{'label':'ota_0','used':1181824,'ota_state':'valid'},
 'partition_after':{'label':'ota_0','used':1182544,'ota_state':'valid'},
 'resource_vs_3eda2ed64':{'bin_delta_bytes':720,'dram_data_delta':-16,'dram_bss_delta':24,'dram_delta_total':8,'iram_text_delta':0,'new_tasks':0}
}
(OUT/'firmware_r3_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=1))
# port probe
port_txt='''端口探测（2026-12-20，当前连接状态）\n/dev/ttyUSB0: CP2102 USB to UART Bridge (10c4:ea60), ID_PATH=pci-0000:00:14.0-usb-0:2:1.0, console/flash\n/dev/ttyUSB1: CH340 USB Serial (1a86:7523), ID_PATH=pci-0000:00:14.0-usb-0:1:1.0, UART1 data\n身份核验：烧录前 esptool read_mac 尾号 C8E4 与 device.info.device_id=IotHub-C8E4 一致；未仅凭端口号推断设备。\n'''
(OUT/'port_probe.txt').write_text(port_txt)
# A pre sanitized json
pre=json.loads(open(SRC/'A_pre.jsonl').read().strip())
pre=mask_json(pre)
(OUT/'phase_a_r3_pre_config.json').write_text(json.dumps(pre,ensure_ascii=False,indent=1))
# boot summary
boot=open(SRC/'A03/boot_70s.log',encoding='utf-8',errors='ignore').read().replace('\r','')
keys=['App version','ELF file SHA256','net_config_state','IP_EVENT_STA_GOT_IP','Starting MQTT','MQTT connected','diag: heap','diag: pipe','Found core dump','Guru','WDT','rst:']
sel=[l for l in boot.splitlines() if any(k in l for k in keys)]
(OUT/'phase_a_r3_boot_ok.txt').write_text(sanitize_text('\n'.join(sel)+'\n'))
san_jsonl(SRC/'A03/status_after_boot.jsonl',OUT/'phase_a_r3_status_a03.jsonl')
# M2U debug raw stream result
try:
    dbg=json.loads((SRC/'debug_m2u/result.json').read_text())
    (OUT/'phase_r3_m2u_stream_debug.json').write_text(json.dumps(mask_json(dbg),ensure_ascii=False,indent=1))
except Exception as e:
    print('debug copy skipped',e)
san_jsonl(SRC/'r3_01_switch.jsonl',OUT/'phase_r3_switch_custom.jsonl')
san_jsonl(SRC/'r3_02_4096.jsonl',OUT/'phase_r3_4096_115200.jsonl')
san_jsonl(SRC/'r3_02b_uart_mqtt.jsonl',OUT/'phase_r3_4096_115200_retest.jsonl')
san_jsonl(SRC/'r3_m2b_check.jsonl',OUT/'phase_r3_m2b_check.jsonl')
san_jsonl(SRC/'r3_03_d01.jsonl',OUT/'phase_r3_d01.jsonl')
san_jsonl(SRC/'r3_04_f05_115200_no_backlog.jsonl',OUT/'phase_r3_f05_attempt_no_backlog.jsonl')
san_jsonl(SRC/'r3_04b_f05.jsonl',OUT/'phase_r3_f05.jsonl')
san_jsonl(SRC/'r3_04c_f06.jsonl',OUT/'phase_r3_f06.jsonl')
san_jsonl(SRC/'r3_05_9600.jsonl',OUT/'phase_r3_9600.jsonl')
# E01A filter
def e1a_filter(o):
    ev=o.get('event')
    if ev=='set_routes' and str(o.get('label','')).startswith('E01A'): return True
    if ev in ('round','admin_cmd','ring_summary') and str(o.get('ring','')).startswith('E01A'): return True
    return False
san_jsonl(SRC/'r3_06_e1.jsonl',OUT/'phase_r3_e1a.jsonl',filter_fn=e1a_filter)
san_jsonl(SRC/'r3_06_e1b.jsonl',OUT/'phase_r3_e1b.jsonl')
san_jsonl(SRC/'r3_06_e1_partial_E01A100_E01B25.jsonl',OUT/'phase_r3_e1_aborted_partial_e01a100_e01b25.jsonl')
# E02
san_jsonl(SRC/'r3_07_e2.jsonl',OUT/'phase_r3_e2.jsonl')
san_jsonl(SRC/'r3_07_e2_run1_harness_bug.jsonl',OUT/'phase_r3_e2_attempt1_harness_accounting.jsonl')
san_jsonl(SRC/'r3_07_e2_run2_partial_gatt_error.jsonl',OUT/'phase_r3_e2_attempt2_partial_gatt_error.jsonl')
san_jsonl(SRC/'r3_07_e2_run3_partial_harness_error.jsonl',OUT/'phase_r3_e2_attempt3_partial_harness_error.jsonl')
san_text(SRC/'r3_07_e2_run3_stdout.log',OUT/'phase_r3_e2_attempt3_stdout.log')
san_text(SRC/'r3_07_e2_stdout.log',OUT/'phase_r3_e2_final_stdout.log')
# restore
san_jsonl(SRC/'phase_g_restore_r2.jsonl',OUT/'phase_g_r3_restore.jsonl')
# restore stdout
san_text(SRC/'restore_verify_r3_stdout.log',OUT/'phase_g_r3_restore_stdout.log')
# observation
if (SRC/'phase_g_observation.jsonl').exists():
    san_jsonl(SRC/'phase_g_observation.jsonl',OUT/'phase_g_r3_observation.jsonl')
# serial parsing epochs
raw=open(SRC/'serial_round3.log',encoding='utf-8',errors='ignore').read().replace('\r','')
lines=raw.splitlines()
boot_idxs=[i for i,l in enumerate(lines) if 'iothub: [boot-1] app_uart_init' in l]
bounds=[0]+boot_idxs+[len(lines)]
epochs=[]
snap_doc={'epochs':[]}
for idx in range(len(bounds)-1):
    seg='\n'.join(lines[bounds[idx]:bounds[idx+1]])
    snaps=parse_pipe_lines(seg)
    ep={'epoch':idx,'start_line':bounds[idx],'end_line':bounds[idx+1]-1,'snapshot_count':len(snaps),'snapshots':snaps}
    if idx==len(bounds)-2:
        latest={}
        for s in snaps: latest[str(s['port'])]=s
        ep['latest_by_port']=latest
    snap_doc['epochs'].append(ep)
(OUT/'phase_r3_pipe_snapshots.json').write_text(json.dumps(snap_doc,ensure_ascii=False))
# PUBACK epoch2
last_seg='\n'.join(lines[boot_idxs[-1]:]) if boot_idxs else raw
pub2=parse_puback_lines(last_seg)
with open(OUT/'phase_r3_puback_epoch2.jsonl','w') as f:
    for p in pub2:
        f.write(json.dumps({'epoch':len(boot_idxs)-1 if boot_idxs else 0,**p},ensure_ascii=False)+'\n')
# E01 dp_enq recheck epoch2
def dp_check(u0,u1,expected,target):
    pre=[p for p in pub2 if p['dev_ms']<=u0]; inw=[p for p in pub2 if u0<p['dev_ms']<=u1+5000]
    base=pre[-1]['dp_enq_bytes'] if pre else None
    end=inw[-1]['dp_enq_bytes'] if inw else None
    return {'window':[u0,u1],'pre_last_puback':pre[-1] if pre else None,'first_in_window':inw[0] if inw else None,
            'last_in_window':inw[-1] if inw else None,'puback_lines_in_window':len(inw),
            'base_dp_enq':base,'end_dp_enq':end,'dp_enq_delta':(end-base) if base is not None and end is not None else None,
            'expected_uplink_bytes':expected,'target_received_bytes':target,
            'local_duplicate_enqueue':bool(base is not None and end is not None and (end-base)>target),
            'note':'computed on boot epoch 2 segment only (after 115200 restore reboot); original E01B summary first_puback field was polluted by earlier boot epoch lines matching same device-ms range and is superseded by this recheck'}
recheck={
 'E01A_UART-BLE-MQTT':dp_check(66111,281007,60000,60000),
 'E01B_UART-MQTT-BLE':dp_check(410905,573299,60000,60000)
}
(OUT/'phase_r3_e1_dp_enq_recheck.json').write_text(json.dumps(recheck,ensure_ascii=False,indent=1))
# serial selected events sanitized
ev_lines=[]
for l in lines:
    if any(k in l for k in ('app_init: App version','app_init: ELF file SHA256','net_config_state','IP_EVENT_STA_GOT_IP','Starting MQTT','MQTT connected','rst:0x','Loaded app from partition','data_pipe: routes applied','diag: pipe[','notify failed','msys out of mbufs','queue full','low-prio publish deferred','config save took','central disconnected')):
        ev_lines.append(l)
(OUT/'phase_r3_serial_events.txt').write_text(sanitize_text('\n'.join(ev_lines)+'\n'))
# notes for E02 attempts
notes='''# E02 尝试说明（脱敏）

- 最终结果：`phase_r3_e2.jsonl`（4 个子项均恢复、无旧字节、无重启；管理命令 during/after 均成功）。
- 尝试 1：`phase_r3_e2_attempt1_harness_accounting.jsonl`。测试脚本把 UART→BLE 已接收字节同时计入 received 与 old_tail，属脚本统计错误；设备和恢复结果正常，未作为最终证据。
- 尝试 2：`phase_r3_e2_attempt2_partial_gatt_error.jsonl`。UART→BLE 8192 B 突发期间，通过 BLE 发送 `device.status` 管理命令收到 GATT 错误 `Insufficient Resource`，脚本中止；同时设备串口出现 `bt_gatts: notify failed: rc=0x6` 与 `bt_gatts: msys out of mbufs (len=30)`（见 `phase_r3_serial_events.txt` 时间点约 718696–718716 ms）。该次记录归类为 BLE 资源不足缺陷 D5（压力期间管理命令间歇不可用），非恢复失败。
- 尝试 3：`phase_r3_e2_attempt3_partial_harness_error.jsonl` / `_stdout.log`。脚本在 `after` 快照失败后对 None 做大小比较触发 TypeError 中止，属测试脚本错误；设备随后已恢复路由并验证正常。
- 最终轮：上述两项脚本错误修正后完整执行；UART→BLE 突发本次全部接收且管理命令成功，但尝试 2 的 D5 记录保留，不作为通过覆盖。
'''
(OUT/'phase_r3_e2_attempts_notes.md').write_text(notes)
# sanitize any copied files check later
print('bundle built',sorted(p.name for p in OUT.iterdir()))
