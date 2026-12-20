import os,sys,re,json,hashlib
from pathlib import Path
sys.path.insert(0,'/tmp/dp06b-r5')
from r3lib import parse_pipe_lines,parse_bletx_lines
SRC=Path('/tmp/dp06b-r5/evidence'); OUT=Path('/tmp/dp06b-r5/bundle/round5')
OUT.mkdir(parents=True,exist_ok=True)
SENS=[(re.compile(r'iothub-[0-9A-Fa-f]{12}'),'iothub-<redacted-mac>'),
      (re.compile(r'(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b'),'<redacted-mac>'),
      (re.compile(r'\b192\.168\.\d{1,3}\.\d{1,3}\b'),'<redacted-lan-ip>')]
MASK_KEYS={'token','mqtt_token','password','passwd','secret','sta_ssid','connected_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','persistent_static_ip','bssid','mac','client_id','bt_device_name','sta_password'}
def mask_net(o):
    if isinstance(o,dict):
        out={}
        for k,v in o.items():
            lk=str(k).lower()
            if lk in MASK_KEYS and v not in (None,''): out[k]='<redacted>'
            elif lk=='mqtt_host' and isinstance(v,str) and v not in ('',None,'<redacted>','<match>','<redacted-host>'): out[k]='<redacted>'
            else: out[k]=mask_net(v)
        return out
    if isinstance(o,list): return [mask_net(x) for x in o]
    return o
def sanitize_text(t):
    for rx,rep in SENS: t=rx.sub(rep,t)
    return t
def san_jsonl(src,dst):
    out=[]
    for line in open(src,encoding='utf-8',errors='ignore'):
        line=line.strip()
        if not line: continue
        try: obj=json.loads(line)
        except Exception: out.append(sanitize_text(line)); continue
        out.append(json.dumps(mask_net(obj),ensure_ascii=False))
    Path(dst).write_text('\n'.join(out)+('\n' if out else ''),encoding='utf-8')
    return len(out)
def san_text(src,dst):
    Path(dst).write_text(sanitize_text(open(src,encoding='utf-8',errors='ignore').read().replace('\r','')),encoding='utf-8')
def fh(p): return hashlib.sha256(open(p,'rb').read()).hexdigest()
binp='/tmp/dp06b-20261220/firmware/build/iothub.bin'; elfp='/tmp/dp06b-20261220/firmware/build/iothub.elf'
manifest={'device':'IotHub-C8E4','firmware_version':'1.3-ae607a1f-dirty','build_sha':'15930a89a',
 'source_base_commit':'ae607a1ffdff50f2bf6cc646704c36a05be1ec00',
 'source_local_patches':['DP-05AB-ae607a1f.patch','DP-06A-on-350f3752c.patch','DP-06B-on-a86e6ce8f.patch'],
 'local_build_root':'/tmp/dp06b-20261220/firmware','bin_size':os.path.getsize(binp),'bin_sha256':fh(binp),'elf_sha256':fh(elfp),
 'esp_idf':'v6.0.3-707-gdac489c6718','compile_time':'Dec 20 2026 10:48:15',
 'flash_port':'/dev/ttyUSB0 (CP2102, 10c4:ea60)','flash_offset':'0x10000','flash_mode':'app-only preserve NVS/partition/bootloader/other partitions',
 'partition_before':{'label':'ota_0','used':1183504,'ota_state':'valid'},'partition_after':{'label':'ota_0','used':1183552,'ota_state':'valid'},
 'resource_vs_a86e6ce8f':{'bin_delta_bytes':48,'dram_delta_bytes':0,'iram_text_delta':0,'new_tasks':0},
 'source_integrity':'firmware source HEAD ae607a1f + DP-05AB/DP-06A/DP-06B local patches; ELF SHA-256 prefix 15930a89a matches build_sha; BIN SHA-256 matches candidate'}
(OUT/'firmware_r5_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=1))
pre=json.loads(open(SRC/'A_pre.jsonl').read().strip()); (OUT/'phase_a_r5_pre_config.json').write_text(json.dumps(mask_net(pre),ensure_ascii=False,indent=1))
boot=open(SRC/'A03/boot_70s.log',errors='ignore').read().replace('\r','')
keys=['App version','ELF file SHA256','net_config_state','IP_EVENT_STA_GOT_IP','Starting MQTT','MQTT connected','Found core dump','diag: heap','diag: pipe','diag: ble_tx','Guru','WDT','rst:']
sel=[l for l in boot.splitlines() if any(k in l for k in keys)]
(OUT/'phase_a_r5_boot_ok.txt').write_text(sanitize_text('\n'.join(sel)+'\n'))
san_jsonl(SRC/'A03/status_after_boot.jsonl',OUT/'phase_a_r5_status_a03.jsonl')
if (SRC/'host_env.txt').exists(): san_text(SRC/'host_env.txt',OUT/'host_env.txt')
(OUT/'port_probe.txt').write_text('端口探测（2026-12-20）\n/dev/ttyUSB0: CP2102 USB to UART Bridge (10c4:ea60), ID_PATH=pci-0000:00:14.0-usb-0:2:1.0, console/flash\n/dev/ttyUSB1: CH340 USB Serial (1a86:7523), ID_PATH=pci-0000:00:14.0-usb-0:1:1.0, UART1 data\n烧录前 esptool read_mac 尾号 C8E4 与 device.info.device_id=IotHub-C8E4 一致。\n')
san_text('/tmp/dp06b-r5/env_override.md',OUT/'phase_r5_environment_override.md')
if (SRC/'r5_param_probe.jsonl').exists(): san_jsonl(SRC/'r5_param_probe.jsonl',OUT/'phase_r5_host_param_probe.jsonl')
for src,dst in [('r5_long_session.jsonl','phase_r5_long_session.jsonl'),('r5_long_phase1_notifications.jsonl','phase_r5_long_phase1_notifications.jsonl')]:
    if (SRC/src).exists(): san_jsonl(SRC/src,OUT/dst)
if (SRC/'r5_long_stdout.log').exists(): san_text(SRC/'r5_long_stdout.log',OUT/'phase_r5_long_stdout.log')
if (SRC/'final_state_r5.jsonl').exists(): san_jsonl(SRC/'final_state_r5.jsonl',OUT/'phase_g_r5_final_state.jsonl')
# serial parsing
raw=open(SRC/'serial_round5.log',errors='ignore').read().replace('\r','')
lines=raw.splitlines()
boots=[i for i,l in enumerate(lines) if 'iothub: [boot-1] app_uart_init' in l]
bounds=[0]+boots+[len(lines)]
diag={'epochs':[],'connection_events':[],'policy_events':[],'param_update_events':[],'idle_events':[]}
for i in range(len(bounds)-1):
    seg='\n'.join(lines[bounds[i]:bounds[i+1]])
    ps=parse_pipe_lines(seg); bt=parse_bletx_lines(seg)
    ep={'epoch':i,'line_range':[bounds[i],bounds[i+1]-1],'pipe_snapshots':ps,'ble_tx_snapshots':bt}
    if i==0:
        last={}
        for s in ps: last[str(s['port'])]=s
        ep['summary']={'ble_tx':bt[-1] if bt else None,'pipe_latest':last}
    diag['epochs'].append(ep)
for idx,l in enumerate(lines):
    m=re.search(r'I \((\d+)\) bt_gatts: central connected \(conn=(\d+)\)',l)
    if m: diag['connection_events'].append({'line':idx,'dev_ms':int(m.group(1)),'event':'connected','conn':int(m.group(2))})
    m=re.search(r'W \((\d+)\) bt_gatts: central disconnected \(reason=0x([0-9a-fA-F]+)\) conn=(\d+) duration_ms=(\d+)',l)
    if m: diag['connection_events'].append({'line':idx,'dev_ms':int(m.group(1)),'event':'disconnected','reason':m.group(2),'conn':int(m.group(3)),'duration_ms':int(m.group(4))})
    m=re.search(r'I \((\d+)\) bt_gatts: conn params policy: central-led conn=(\d+) itvl_us=(\d+) lat=(\d+) sup=(\d+)ms',l)
    if m: diag['policy_events'].append({'line':idx,'dev_ms':int(m.group(1)),'conn':int(m.group(2)),'itvl_us':int(m.group(3)),'lat':int(m.group(4)),'sup_ms':int(m.group(5))})
    if 'conn params: status=' in l or 'conn params policy' in l and 'find_rc' in l:
        diag['param_update_events'].append(sanitize_text(l))
    if 'idle terminate' in l:
        diag['idle_events'].append({'line':idx,'text':sanitize_text(l)})
(OUT/'phase_r5_diag_epochs.json').write_text(json.dumps(diag,ensure_ascii=False,indent=0))
ev=[]
for l in lines:
    if any(k in l for k in ('app_init: App version','app_init: ELF file SHA256','net_config_state','IP_EVENT_STA_GOT_IP','Starting MQTT','MQTT connected','rst:0x','Loaded app from partition','data_pipe: routes applied','diag: ble_tx','diag: pipe[','central connected','central disconnected','conn params','idle terminate','notify failed','msys out of mbufs','queue full','Guru','WDT')):
        ev.append(l)
(OUT/'phase_r5_serial_events.txt').write_text(sanitize_text('\n'.join(ev)+'\n'))
print('r5 bundle built',sorted(p.name for p in OUT.iterdir()))
