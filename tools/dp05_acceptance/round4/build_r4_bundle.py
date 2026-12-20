import os,sys,re,json,hashlib
from pathlib import Path
sys.path.insert(0,'/tmp/dp06a-r4')
from r3lib import parse_pipe_lines,parse_bletx_lines,parse_puback_lines,parse_boot_epochs
SRC=Path('/tmp/dp06a-r4/evidence'); OUT=Path('/tmp/dp06a-r4/bundle/round4')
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
            elif lk in ('mqtt_host',) and isinstance(v,str) and v not in ('',None,'<redacted>','<match>','<redacted-host>'): out[k]='<redacted>'
            else: out[k]=mask_net(v)
        return out
    if isinstance(o,list): return [mask_net(x) for x in o]
    return o
def sanitize_text(t):
    for rx,rep in SENS: t=rx.sub(rep,t)
    return t
def san_jsonl(src,dst,filter_fn=None):
    out=[]
    for line in open(src,encoding='utf-8',errors='ignore'):
        line=line.strip()
        if not line: continue
        try: obj=json.loads(line)
        except Exception: out.append(sanitize_text(line)); continue
        if filter_fn and not filter_fn(obj): continue
        out.append(json.dumps(mask_net(obj),ensure_ascii=False))
    Path(dst).write_text('\n'.join(out)+('\n' if out else ''),encoding='utf-8')
    return len(out)
def san_text(src,dst):
    t=open(src,encoding='utf-8',errors='ignore').read().replace('\r','')
    Path(dst).write_text(sanitize_text(t),encoding='utf-8')
def fh(p): return hashlib.sha256(open(p,'rb').read()).hexdigest()
binp='/tmp/dp06a-20261220/firmware/build/iothub.bin'; elfp='/tmp/dp06a-20261220/firmware/build/iothub.elf'
manifest={
 'device':'IotHub-C8E4','firmware_version':'1.3-ae607a1f-dirty','build_sha':'a86e6ce8f',
 'source_base_commit':'ae607a1ffdff50f2bf6cc646704c36a05be1ec00',
 'source_local_patches':['DP-05AB-ae607a1f.patch (Round3)','DP-06A-on-350f3752c.patch (Round4; cumulative DP-05AB+DP-06A)'],
 'local_build_root':'/tmp/dp06a-20261220/firmware',
 'bin_size':os.path.getsize(binp),'bin_sha256':fh(binp),'elf_sha256':fh(elfp),
 'esp_idf':'v6.0.3-707-gdac489c6718','compile_time':'Dec 20 2026 09:45:34',
 'flash_port':'/dev/ttyUSB0 (CP2102, 10c4:ea60)','flash_offset':'0x10000',
 'flash_mode':'app-only, preserve NVS/partition/bootloader/other partitions',
 'partition_before':{'label':'ota_0','used':1182544,'ota_state':'valid'},
 'partition_after':{'label':'ota_0','used':1183504,'ota_state':'valid'},
 'resource_vs_350f3752c':{'bin_delta_bytes':960,'dram_delta_bytes':80,'iram_text_delta':0,'new_tasks':0},
 'source_integrity':'firmware source HEAD ae607a1f + DP-05AB/DP-06A local patches; ELF SHA-256 prefix a86e6ce8f matches build_sha; BIN SHA-256 matches provided candidate'
}
(OUT/'firmware_r4_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=1))
# pre config
pre=json.loads(open(SRC/'A_pre.jsonl').read().strip())
(OUT/'phase_a_r4_pre_config.json').write_text(json.dumps(mask_net(pre),ensure_ascii=False,indent=1))
# boot summary
boot=open(SRC/'A03/boot_70s.log',errors='ignore').read().replace('\r','')
keys=['App version','ELF file SHA256','net_config_state','IP_EVENT_STA_GOT_IP','Starting MQTT','MQTT connected','Found core dump','diag: heap','diag: pipe','diag: ble_tx','Guru','WDT','rst:','s error','E (']
sel=[l for l in boot.splitlines() if any(k in l for k in keys)]
(OUT/'phase_a_r4_boot_ok.txt').write_text(sanitize_text('\n'.join(sel)+'\n'))
san_jsonl(SRC/'A03/status_after_boot.jsonl',OUT/'phase_a_r4_status_a03.jsonl')
(OUT/'port_probe.txt').write_text('''端口探测（2026-12-20，当前连接状态）\n/dev/ttyUSB0: CP2102 USB to UART Bridge (10c4:ea60), ID_PATH=pci-0000:00:14.0-usb-0:2:1.0, console/flash\n/dev/ttyUSB1: CH340 USB Serial (1a86:7523), ID_PATH=pci-0000:00:14.0-usb-0:1:1.0, UART1 data\n身份核验：烧录前 esptool read_mac 尾号 C8E4 与 device.info.device_id=IotHub-C8E4 一致。\n''')
san_jsonl(SRC/'r4_01_switch.jsonl',OUT/'phase_r4_switch_custom.jsonl')
san_jsonl(SRC/'r4_01_ble_long.jsonl',OUT/'phase_r4_f01_m2b_u2b.jsonl')
san_jsonl(SRC/'r4_01b_ble_bidir.jsonl',OUT/'phase_r4_f01_b2m_and_route_error_attempt.jsonl')
san_jsonl(SRC/'r4_01c_ble_b2u.jsonl',OUT/'phase_r4_f01_b2u.jsonl')
san_jsonl(SRC/'r4_02_f05_f06.jsonl',OUT/'phase_r4_f05_f06.jsonl')
san_jsonl(SRC/'debug_f06_unsub.jsonl',OUT/'phase_r4_f06_unsub_debug.jsonl')
san_jsonl(SRC/'r4_02b_f06_unsub.jsonl',OUT/'phase_r4_f06_unsub_retest.jsonl')
san_jsonl(SRC/'r4_03_e02_mgmt.jsonl',OUT/'phase_r4_e02_mgmt.jsonl')
san_jsonl(SRC/'r4_06_e1a.jsonl',OUT/'phase_r4_e1a.jsonl')
san_jsonl(SRC/'r4_06_e1b.jsonl',OUT/'phase_r4_e1b.jsonl')
san_jsonl(SRC/'r4_04_uart_mqtt.jsonl',OUT/'phase_r4_uart_mqtt.jsonl')
san_jsonl(SRC/'phase_g_restore_r2.jsonl',OUT/'phase_g_r4_restore.jsonl')
for f in ['r4_01b_ble_bidir_stdout.log','r4_01c_ble_b2u_stdout.log','r4_02_f05_f06_stdout.log','r4_02b_f06_unsub_stdout.log','r4_03_e02_mgmt_stdout.log','r4_06_e1a_stdout.log','r4_06_e1b_stdout.log','r4_04_uart_mqtt_stdout.log','restore_verify_r4_stdout.log','debug_f06_unsub_stdout.log']:
    if (SRC/f).exists(): san_text(SRC/f,OUT/('phase_'+f.replace('.log','.log')))
# final state & obs if exist
for src,dst in [('final_state_r4.jsonl','phase_g_r4_final_state.jsonl'),('phase_g_observation.jsonl','phase_g_r4_observation.jsonl')]:
    if (SRC/src).exists(): san_jsonl(SRC/src,OUT/dst)
# serial parsing
raw=open(SRC/'serial_round4.log',errors='ignore').read().replace('\r','')
lines=raw.splitlines(); boots=[i for i,l in enumerate(lines) if 'iothub: [boot-1] app_uart_init' in l]
bounds=[0]+boots+[len(lines)]
diag={'epochs':[]}
for i in range(len(bounds)-1):
    seg='\n'.join(lines[bounds[i]:bounds[i+1]])
    ps=parse_pipe_lines(seg); bt=parse_bletx_lines(seg); pub=parse_puback_lines(seg)
    ep={'epoch':i,'line_range':[bounds[i],bounds[i+1]-1],'pipe_snapshots':ps,'ble_tx_snapshots':bt,'puback_lines':len(pub)}
    if i==0:
        ep['summary']={'ble_tx':{'deferred':bt[-1]['deferred'] if bt else None,'partial':bt[-1]['partial'] if bt else None,'resumed':bt[-1]['resumed'] if bt else None},
                       'pipe':{str(p):{k:ps[-1][k] if False else None for k in ()} for p in ()}}
        last={}
        for s in ps: last[str(s['port'])]=s
        ep['summary']['pipe_latest']=last
        # key sub-window deltas via nearest snapshots
        def snap_at(port,ref):
            arr=[s for s in ps if s['port']==port]
            return min(arr,key=lambda x:abs(x['dev_ms']-ref)) if arr else None
        def bletx_at(ref):
            return min(bt,key=lambda x:abs(x['dev_ms']-ref)) if bt else None
        def delta_window(name,start,end):
            out={'name':name,'window':[start,end]}
            for port in (0,1,2):
                a=snap_at(port,start); b=snap_at(port,end)
                if a and b:
                    out[f'pipe{port}']={'from_ms':a['dev_ms'],'to_ms':b['dev_ms'],'delta':{k:b[k]-a[k] for k in ('rx','overrun','tx','drop','busy_timeout')},'peak_to':b['peak']}
            ba=bletx_at(start); bb=bletx_at(end)
            if ba and bb:
                out['ble_tx']={'from_ms':ba['dev_ms'],'to_ms':bb['dev_ms'],'delta':{k:bb[k]-ba[k] for k in ('deferred','partial','resumed')}}
            return out
        # windows from test records
        ep['summary']['key_windows']=[
            delta_window('F01_M2B_U2B_30+30',91612,271812),
            delta_window('F05_F06_E02_E01_115200_tail',271812,1172902),
            delta_window('E02_only',673383,692690),
            delta_window('E01A_B_only',718032,1064873),
        ]
    diag['epochs'].append(ep)
    if i==0:
        with open(OUT/'phase_r4_puback_epoch0.jsonl','w') as f:
            for p in pub: f.write(json.dumps({'epoch':0,**p},ensure_ascii=False)+'\n')
(OUT/'phase_r4_diag_epochs.json').write_text(json.dumps(diag,ensure_ascii=False,indent=0))
# serial selected events sanitized
ev_lines=[]
for l in lines:
    if any(k in l for k in ('app_init: App version','app_init: ELF file SHA256','net_config_state','IP_EVENT_STA_GOT_IP','Starting MQTT','MQTT connected','rst:0x','Loaded app from partition','data_pipe: routes applied','diag: ble_tx','diag: pipe[','data TX subscribe','cmd TX subscribe','notify failed','msys out of mbufs','queue full','Guru','WDT','s error','E (')):
        ev_lines.append(l)
(OUT/'phase_r4_serial_events.txt').write_text(sanitize_text('\n'.join(ev_lines)+'\n'))
# F06 unsub retest serial window from summary uptime
try:
    rows=[json.loads(l) for l in open(SRC/'r4_02b_f06_unsub.jsonl')]
    sm=[r for r in rows if r.get('event')=='summary'][0]
    u0,u1=sm['uptime_start'],sm['uptime_end']
    win=[]
    for l in lines:
        m=re.search(r'^I \((\d+)\)',l)
        if m and u0-500<=int(m.group(1))<=u1+500:
            if any(k in l for k in ('subscribe','notify','att_handle','routes applied','ble_tx','pipe[1]')):
                win.append(l)
    (OUT/'phase_r4_f06_unsub_serial_window.txt').write_text(sanitize_text('\n'.join(win)+'\n'))
except Exception as e:
    print('f06 serial window skipped',e)
print('bundle built',sorted(p.name for p in OUT.iterdir()))
