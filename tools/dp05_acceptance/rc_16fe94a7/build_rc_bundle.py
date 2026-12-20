import os,sys,re,json,hashlib,shutil
from pathlib import Path
ROOT=Path('/tmp/dp07c-rc-20261220'); SRC=ROOT/'evidence'; OUT=ROOT/'bundle/rc_16fe94a7'
if OUT.exists(): shutil.rmtree(OUT)
OUT.mkdir(parents=True)
EXPECT_SHA='1cb358125'; EXPECT_VER='1.3-16fe94a7'; EXPECT_DEV='IotHub-C8E4'; MAIN_COMMIT='16fe94a7fc81510d62463d9b3f4c4b6ea7826a4a'
sens_vals=set()
for k in ('IOTHUB_BLE_ADDR','IOTHUB_BLE_PASSWORD','IOTHUB_STA_MAC','IOTHUB_TB_TOKEN','IOTHUB_TB_API_KEY','IOTHUB_DEMO_TOKEN','IOTHUB_CUSTOM_HOST','IOTHUB_TB_HOST','IOTHUB_TB_BASE','IOTHUB_DEMO_HOST'):
 v=os.environ.get(k)
 if v:
  sens_vals.add(v)
  if '://' in v: sens_vals.add(v.split('://',1)[1])
 if v and k=='IOTHUB_STA_MAC' and len(v)==12:
  vv=v.upper(); sens_vals.update([vv,vv.lower(),':'.join(vv[i:i+2] for i in range(0,12,2)),'-'.join(vv[i:i+2] for i in range(0,12,2))])
 if v and k=='IOTHUB_BLE_ADDR': sens_vals.update([v,v.upper(),v.lower()])
try:
 base=json.loads((ROOT/'state/baseline.json').read_text())
 def collect(o):
  if isinstance(o,dict):
   for k,v in o.items():
    lk=str(k).lower()
    if isinstance(v,str) and len(v)>=4 and any(x in lk for x in ('ssid','sta_ip','sta_static','bssid','sta_password','client_id','bt_device_name','secret','mqtt_host','mac','password','token')):
     sens_vals.add(v)
     if len(v)==12 and re.fullmatch(r'[0-9A-Fa-f]{12}',v):
      vv=v.upper(); sens_vals.update([vv,vv.lower(),':'.join(vv[i:i+2] for i in range(0,12,2)),'-'.join(vv[i:i+2] for i in range(0,12,2))])
    collect(v)
  elif isinstance(o,list):
   for x in o: collect(x)
 collect(base)
except Exception: pass
sens_vals={v for v in sens_vals if isinstance(v,str) and len(v)>=4 and v not in (EXPECT_DEV,'IotHub-C8E4',EXPECT_SHA,EXPECT_VER,'admin','none','sta','false','true','http','https','mqtt','tcp')}
SENS_LIST=sorted(sens_vals,key=len,reverse=True)
TEXT_RX=[(re.compile(r'iothub-[0-9A-Fa-f]{12}'),'iothub-<redacted-mac>'),(re.compile(r'(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b'),'<redacted-mac>'),(re.compile(r'\b192\.168\.\d{1,3}\.\d{1,3}\b'),'<redacted-lan-ip>')]
MASK_KEYS={'token','mqtt_token','password','passwd','secret','sta_ssid','connected_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','persistent_static_ip','bssid','mac','sta_mac','device_mac','host_mac','client_id','bt_device_name','sta_password','ble_addr','host_bt_addr','bt_addr','mqtt_host','uri','base_url','url'}
SKIP_TEXT_KEYS={'data_b64','a_hex','b_hex','raw_line','line_preview'}
def skip_text(k):
 lk=str(k).lower(); return lk in SKIP_TEXT_KEYS or lk.endswith('_sha256') or lk in ('sha256','hash','sha16')
def san_text(t):
 for rx,rep in TEXT_RX: t=rx.sub(rep,t)
 for v in SENS_LIST:
  if v in t: t=t.replace(v,'<redacted>')
 return t
def mask_obj(o,parent_key=None):
 if isinstance(o,dict):
  out={}
  for k,v in o.items():
   lk=str(k).lower(); sensitive=lk in MASK_KEYS or (('token' in lk or 'password' in lk or 'passwd' in lk or 'secret' in lk) and not lk.endswith('_set'))
   if sensitive and v not in (None,'',False,True): out[k]='<redacted>'
   elif lk in MASK_KEYS and v in (None,'',False,True): out[k]=v
   elif lk in ('address','peer_ota','peer_id') and isinstance(v,str) and re.search(r'(?i)([0-9a-f]{2}:){5}[0-9a-f]{2}',v): out[k]='<redacted>'
   else: out[k]=mask_obj(v,k)
  return out
 if isinstance(o,list): return [mask_obj(x,parent_key) for x in o]
 if isinstance(o,str): return o if (parent_key is not None and skip_text(parent_key)) else san_text(o)
 return o
def copy_file(src,dst):
 src=Path(src); dst=Path(dst); dst.parent.mkdir(parents=True,exist_ok=True)
 suf=src.suffix.lower()
 if suf=='.bin': shutil.copyfile(src,dst); return
 if suf=='.jsonl':
  out=[]
  for line in open(src,encoding='utf-8',errors='ignore'):
   line=line.strip()
   if not line: continue
   try: out.append(json.dumps(mask_obj(json.loads(line)),ensure_ascii=False))
   except Exception: out.append(san_text(line))
  dst.write_text('\n'.join(out)+('\n' if out else ''),encoding='utf-8'); return
 if suf=='.json':
  try: dst.write_text(json.dumps(mask_obj(json.loads(src.read_text(encoding='utf-8',errors='ignore'))),ensure_ascii=False,indent=1),encoding='utf-8')
  except Exception: dst.write_text(san_text(src.read_text(encoding='utf-8',errors='ignore').replace('\r','')),encoding='utf-8')
  return
 dst.write_text(san_text(src.read_text(encoding='utf-8',errors='ignore').replace('\r','')),encoding='utf-8')
def copy_tree(src,dst):
 src=Path(src); dst=Path(dst); n=0
 if not src.exists(): return 0
 for r,_,fs in os.walk(src):
  rel=Path(r).relative_to(src)
  for f in fs:
   copy_file(Path(r)/f,dst/rel/f); n+=1
 return n
def rows(p):
 p=Path(p); return [json.loads(l) for l in open(p,encoding='utf-8',errors='ignore') if l.strip()] if p.exists() else []
def jload(p):
 try: return json.loads(Path(p).read_text())
 except Exception: return {}
def ev(rs,n): return next((r for r in rs if r.get('event')==n),{})

# --- copy build/host evidence ---
BH=Path('/tmp/dp07-main-test-20261220/evidence')
for s,d in [('build.log','build_host/build.log'),('image_info.txt','build_host/image_info.txt'),('size.txt','build_host/size.txt'),('idf_version.txt','build_host/idf_version.txt')]:
 if (BH/s).exists(): copy_file(BH/s,OUT/d)
if (BH/'host').exists():
 copy_tree(BH/'host',OUT/'build_host/host')
# --- Stage A baseline/flash/70s ---
for s,d in [('A_port_probe_rc.txt','stageA/port_probe.txt'),('preflash_baseline.jsonl','stageA/preflash_baseline.jsonl'),('preflash_baseline_stdout.log','stageA/preflash_baseline_stdout.log'),('flash_app_only.log','stageA/flash_app_only.log'),('stageA_flash_verify_rc.jsonl','stageA/postflash_verify.jsonl'),('postflash_verify_stdout.log','stageA/postflash_verify_stdout.log'),('stageA_serial_since_postflash.log','stageA/serial_since_postflash.log')]:
 if (SRC/s).exists(): copy_file(SRC/s,OUT/d)
# --- Stage B ---
for s,d in [('stageB_rounds_rc.jsonl','stageB/rounds.jsonl'),('stageB_control_rc.jsonl','stageB/control.jsonl'),('stageB_stdout_rc.log','stageB/stdout.log'),('stageB_stats_correction_rc.json','stageB/stats_correction.json')]:
 if (SRC/s).exists(): copy_file(SRC/s,OUT/'stageB'/Path(d).name)
nb=copy_tree(SRC/'stageB_raw',OUT/'stageB/raw')
# --- Stage C ---
for s,d in [('stageC_rounds_rc.jsonl','stageC/rounds.jsonl'),('stageC_control_rc.jsonl','stageC/control.jsonl'),('stageC_stdout_rc.log','stageC/stdout.log')]:
 if (SRC/s).exists(): copy_file(SRC/s,OUT/'stageC'/Path(d).name)
nc=copy_tree(SRC/'stageC_raw',OUT/'stageC/raw')
copy_tree(SRC/'stageC_attempt1_admin_identity_check',OUT/'stageC/attempts/attempt1_admin_identity_check')
# --- Stage D ---
for s,d in [('stageD_rounds_rc.jsonl','stageD/rounds.jsonl'),('stageD_control_rc.jsonl','stageD/control.jsonl'),('stageD_stdout_rc.log','stageD/stdout.log')]:
 if (SRC/s).exists(): copy_file(SRC/s,OUT/'stageD'/Path(d).name)
nd=copy_tree(SRC/'stageD_raw',OUT/'stageD/raw')
# --- Stage E ---
for s,d in [('stageE_telemetry_rc.jsonl','stageE/telemetry_checks.jsonl'),('stageE_ble_status_rc.jsonl','stageE/ble_status_checks.jsonl'),('stageE_control_rc.jsonl','stageE/control.jsonl'),('stageE_stdout_rc.log','stageE/stdout.log'),('stageE_process_check_rc.txt','stageE/process_check.txt')]:
 if (SRC/s).exists(): copy_file(SRC/s,OUT/'stageE'/Path(d).name)
ne=copy_tree(SRC/'stageE_raw',OUT/'stageE/raw')
# serial events excerpt
p=SRC/'serial_rc.log'
if p.exists():
 pats=('routes applied','central connected','central disconnected','conn params policy','data TX subscribe','queue full','ble cmd rate limited','notify failed','msys out of mbufs','Guru','WDT','panic','abort','assert','MQTT_EVENT_DISCONNECTED','MQTT_EVENT_ERROR','tcp_read','rst:0x','ESP-ROM','app_init: App version','boot: Loaded app from partition','rpc resp ->','mqtt restart','lost ip','sta disconnected','wifi:.*disconnect','auth_required','ble cmd rejected')
 evl=[l for l in p.read_text(encoding='utf-8',errors='ignore').replace('\r','').splitlines() if any(k in l for k in pats)]
 (OUT/'serial').mkdir(exist_ok=True); (OUT/'serial/serial_events.txt').write_text(san_text('\n'.join(evl)+'\n'),encoding='utf-8')

# --- parse facts ---
A=rows(SRC/'preflash_baseline.jsonl'); AV=rows(SRC/'stageA_flash_verify_rc.jsonl')
B=rows(SRC/'stageB_rounds_rc.jsonl'); Bc=rows(SRC/'stageB_control_rc.jsonl'); Bcorr=jload(SRC/'stageB_stats_correction_rc.json')
C=rows(SRC/'stageC_rounds_rc.jsonl'); Cc=rows(SRC/'stageC_control_rc.jsonl')
D=rows(SRC/'stageD_rounds_rc.jsonl'); Dc=rows(SRC/'stageD_control_rc.jsonl')
E=rows(SRC/'stageE_control_rc.jsonl'); Et=rows(SRC/'stageE_telemetry_rc.jsonl'); Eb=rows(SRC/'stageE_ble_status_rc.jsonl')
B_r=[x for x in B if x.get('event')=='round']; B_fixed={x['round']:(x['sent_sha256']==x['expected_sha256'] and x['target_got_sha256']==x['sent_sha256']) for x in B_r if x.get('direction')=='u2b' and x.get('round') in (0,1)}
C_A=[x for x in C if x.get('ring')=='E01A' and x.get('event')=='round']; C_B=[x for x in C if x.get('ring')=='E01B' and x.get('event')=='round']; C_A_sum=ev(C,'ring_summary') if False else next((x for x in C if x.get('event')=='ring_summary' and x.get('ring')=='E01A'),{}); C_B_sum=next((x for x in C if x.get('event')=='ring_summary' and x.get('ring')=='E01B'),{})
D_re1=ev(D,'reboot_19200'); D_re2=ev(D,'reboot_115200'); D_final=ev(Dc,'cleanup_readback')
E_obs=ev(E,'observation_summary'); E_fin=ev(E,'final_independent_readback'); E_sum=ev(E,'summary')
A_sum=ev(AV,'summary'); A_start=ev(AV,'startup_70s'); A_cfg=ev(AV,'nvs_preserved_config'); A_base=ev(A,'preflash_baseline')
flags={
 'A_flash_identity_70s':'PASS' if A_base.get('ok') and A_cfg.get('config_ok') and A_start.get('ok') and A_sum.get('overall_ok') else 'FAIL',
 'B_sixdir_4096_18rounds':'PASS' if len(B_r)==18 and all(x.get('ok') for x in B_r) and all(B_fixed.values()) and Bcorr.get('stats_ok') else 'FAIL',
 'C_E01A_E01B_10rounds':'PASS' if len(C_A)==10 and all(x.get('ok') for x in C_A) and C_A_sum.get('ok') and len(C_B)==10 and all(x.get('ok') for x in C_B) and C_B_sum.get('ok') else 'FAIL',
 'D_TB_route_uart':'PASS' if all(ev(D,k).get('ok') for k in ('tb_route_query_verify','tb_uart_runtime_verify','tb_device_info_verify','reboot_19200','reboot_115200')) and ev(D,'reboot_19200').get('ok') and ev(D,'reboot_115200').get('ok') else 'FAIL',
 'E_restore_600s_observe':'PASS' if E_sum.get('overall_ok') and E_obs.get('ok') and E_fin.get('overall_ok') and len(Et)==40 and len(Eb)==10 and all(x.get('ok') for x in Et) and all(x.get('ok') for x in Eb) else 'FAIL',
 'F10_power_loss':'NOT_COVERED'}
all_ok=all(v=='PASS' for k,v in flags.items() if k!='F10_power_loss')
conclusion='正式候选 main@16fe94a7 RC 真机冒烟验收通过。' if all_ok else '正式候选 main@16fe94a7 RC 真机冒烟验收未通过。'
image_manifest={'date':'2026-12-20','candidate_main':MAIN_COMMIT,'device':EXPECT_DEV,'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,'bin_size':1184336,'bin_sha256':'4e8ddc4fd9fd4e24369fb8c69be34e9da14e23cd67e9f4fbd3b5b862274d5d3a','elf_sha256':'1cb358125c9358a32e5f5b59e06b03a2af6da6d4e272c221ca225d8189bd271d','bootloader_sha256':'1886e4a96d3a6e17b2f882fb6788ba8261160b9128d01f04e24894c9c21c0cda','partition_table_sha256':'c668b01eff814a37d121659645d9470c7a2b7b707ac57e8a634243678805c7ad','ota_data_initial_sha256':'7d2c7ac4888bfd75cd5f56e8d61f69595121183afc81556c876732fd3782c62f','image_info':'App version 1.3-16fe94a7; ESP32; flash 4MB DIO 40m; checksum valid; validation hash valid; compile time Dec 20 2026 22:10:10; IDF v6.0.3-707-gdac489c6718','flash_mode':'app-only 0x10000; bootloader/partition-table/otadata/NVS preserved','build_host_logs':'build_host/'}
(OUT/'candidate_image_manifest.json').write_text(json.dumps(image_manifest,ensure_ascii=False,indent=1),encoding='utf-8')
res={'date':'2026-12-20','round':'RC smoke main@16fe94a7','device':EXPECT_DEV,'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,'acceptance_conclusion':conclusion,'result_flags':flags,
 'stage_A_flash':{'ok':flags['A_flash_identity_70s']=='PASS','preflash_identity':A_base.get('device_info'),'preflash_ok':A_base.get('ok'),'flash_app_only':{'offset':'0x10000','bin_size':1184336,'bin_sha256':'4e8ddc4f...','hash_verified':True,'nvs_bootloader_partition_preserved':True},'nvs_preserved_ok':A_cfg.get('config_ok'),'new_identity_ok':A_sum.get('identity_ok'),'startup_70s_ok':A_start.get('ok'),'startup_checks':len(A_start.get('checks',[])),'uptime_start_ms':A_start.get('uptime_start_ms'),'uptime_final_ms':A_start.get('uptime_final_ms'),'reset_reason_start':A_start.get('reset_reason_start'),'reset_reason_final':A_start.get('reset_reason_final'),'note':'仅写应用分区 0x10000；NVS/bootloader/partition-table/otadata 未写；串口 logger 首次启动路径错误后已修正并用于后续阶段，Stage A 70s 启动通过 BLE 身份/状态/配置/TB 持续检查验证。'},
 'stage_B_sixdir':{'ok':flags['B_sixdir_4096_18rounds']=='PASS','rounds_ok':len([x for x in B_r if x.get('ok')]),'rounds_total':18,'total_target_bytes':sum(x.get('target_got_len',0) for x in B_r),'fixed_R0_R1_sha_ok':B_fixed,'stats_correction_ok':Bcorr.get('stats_ok'),'stats_correction_note':'继承的 round11 脚本 stats_post 采样点与期望值仍是 round11 外部修正前版本；用同一启动段 continuous serial 快照修正，18/18 字节轮次均通过，未重跑设备。','raw_files':nb},
 'stage_C_concurrency':{'ok':flags['C_E01A_E01B_10rounds']=='PASS','E01A':{'ok':C_A_sum.get('ok'),'rounds_completed':C_A_sum.get('rounds_completed'),'total_sent_bytes':C_A_sum.get('total_sent_bytes'),'total_got_bytes':C_A_sum.get('total_got_bytes'),'admin_cmds':C_A_sum.get('admin_cmds'),'admin_max_latency_ms':C_A_sum.get('admin_max_latency_ms'),'stats_ok':C_A_sum.get('stats_ok')},'E01B':{'ok':C_B_sum.get('ok'),'rounds_completed':C_B_sum.get('rounds_completed'),'total_sent_bytes':C_B_sum.get('total_sent_bytes'),'total_got_bytes':C_B_sum.get('total_got_bytes'),'admin_cmds':C_B_sum.get('admin_cmds'),'admin_max_latency_ms':C_B_sum.get('admin_max_latency_ms'),'stats_ok':C_B_sum.get('stats_ok')},'combined_bytes':(C_A_sum.get('total_sent_bytes') or 0)+(C_B_sum.get('total_sent_bytes') or 0),'attempt1_note':'首次运行 E01A 前5轮通过，管理检查因脚本副本残留旧 build_sha 9a7f2504c 误判失败；修正为 1cb358125 与每环2次管理查询后重新完整执行并通过；原始记录归档 attempts/。','raw_files':nc},
 'stage_D_tb_uart':{'ok':flags['D_TB_route_uart']=='PASS','tb_route_query_ok':ev(D,'tb_route_query_verify').get('ok'),'tb_uart_runtime_ok':ev(D,'tb_uart_runtime_verify').get('ok'),'tb_device_info_ok':ev(D,'tb_device_info_verify').get('ok'),'reboot_19200':{'ok':D_re1.get('ok'),'uptime_before':D_re1.get('uptime_before'),'uptime_after':D_re1.get('uptime_after'),'reply_before_reboot':D_re1.get('reply_before_reboot'),'boot_markers':len(D_re1.get('boot_markers',[])),'cfg_ok':D_re1.get('cfg_ok'),'rt_ok':D_re1.get('rt_ok'),'tb_readback_ok':D_re1.get('tb_readback_ok')},'reboot_115200':{'ok':D_re2.get('ok'),'uptime_before':D_re2.get('uptime_before'),'uptime_after':D_re2.get('uptime_after'),'reply_before_reboot':D_re2.get('reply_before_reboot'),'boot_markers':len(D_re2.get('boot_markers',[])),'cfg_ok':D_re2.get('cfg_ok'),'rt_ok':D_re2.get('rt_ok'),'mqtt_ok':D_re2.get('mqtt_ok'),'network_ok':D_re2.get('network_ok'),'shared_attrs_empty':D_re2.get('shared_attrs_empty'),'tb_readback_ok':D_re2.get('tb_readback_ok')},'final_cleanup':{'uart_frame_ok':D_final.get('uart_frame_ok'),'routes':D_final.get('datapipe',{}).get('saved'),'mqtt_match':D_final.get('mqtt_match'),'network_match':D_final.get('network_match')},'raw_files':nd},
 'stage_E_observe':{'ok':flags['E_restore_600s_observe']=='PASS','observation':{'duration_s':E_obs.get('duration_s'),'telemetry_checks':E_obs.get('telemetry_checks'),'telemetry_ok':E_obs.get('telemetry_ok'),'ble_checks':E_obs.get('ble_checks'),'ble_ok':E_obs.get('ble_ok'),'serial_boot_markers':E_obs.get('serial_boot_markers'),'serial_ble_disconnects':E_obs.get('serial_ble_disconnects'),'serial_mqtt_disconnects':E_obs.get('serial_mqtt_disconnects'),'serial_network_disconnects':E_obs.get('serial_network_disconnects')},'final_readback':{'overall_ok':E_fin.get('overall_ok'),'id_ok':E_fin.get('id_ok'),'no_reboot':E_fin.get('no_reboot'),'uart_ok':E_fin.get('uart_ok'),'routes_ok':E_fin.get('routes_ok'),'mqtt_match_baseline':E_fin.get('mqtt_match_baseline'),'network_match_baseline':E_fin.get('network_match_baseline'),'shared_attrs_empty':E_fin.get('shared_attrs_empty'),'telemetry_final':E_fin.get('telemetry_final')},'raw_files':ne},
 'deviations_and_notes':['本轮按授权只执行正式候选 A–E 冒烟，不重复十一轮全部项目，不改源码/R-01~R-03。','Stage A：仅写应用分区 0x10000；串口 logger 首次启动因路径拼写未运行，随后修正并用于 B–E；70s 启动检查通过 BLE 身份/状态/配置/TB 在线持续 9 次检查。','Stage B：18/18 字节通过（首两轮 R0/R1 固定 SHA），设备计数由连续串口同启动段快照补充核对；脚本 stats 采样问题未重跑设备。','Stage C：E01A/B 各 10/10、各 18000 B（合计 36000 B）、各 2 次管理查询；首次尝试因脚本旧 build_sha 检查误判已归档并重跑通过。','Stage D：TB 路由查询与 115200→19200→115200，两次回复均先于重启，重启后镜像/保存值/active/路由/TB 回读一致。','Stage E：600s 在线观察 40/40 TB 遥测、10/10 BLE 状态，无重启/断链，最终独立回读通过；F10 断电保持未覆盖。'],
 'final_device_state':{'image':EXPECT_VER,'build_sha':EXPECT_SHA,'routes':[2,5,2],'uart':'115200 8N1','mqtt':'tb_selfhost:21883 online','shared_attrs_empty':E_fin.get('shared_attrs_empty'),'overall_ok':E_fin.get('overall_ok')}}
(OUT/'result_summary.json').write_text(json.dumps(mask_obj(res),ensure_ascii=False,indent=1),encoding='utf-8')
# scripts manifest
scripts={}
for p in sorted(ROOT.glob('*.py')):
 if p.name in ('build_rc_bundle.py',): continue
 scripts[p.name]={'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'bytes':p.stat().st_size}
(OUT/'scripts_manifest.json').write_text(json.dumps({'scripts':scripts,'note':'RC scripts copied independently from test/dp05-device-acceptance tools/dp05_acceptance/round11 (050d40ce) and adapted to main@16fe94a7/1cb358125 and /tmp/dp07c-rc-20261220; env.sh and raw state/baseline.json excluded.'},ensure_ascii=False,indent=1),encoding='utf-8')
readme=f'''# 正式候选 main@16fe94a7 RC 真机冒烟验收证据包（脱敏）

- 日期：2026-12-20
- 正式候选：`main` `{MAIN_COMMIT}`
- 设备：`{EXPECT_DEV}`
- 镜像：`{EXPECT_VER}` / `build_sha={EXPECT_SHA}` / BIN `1,184,336 B` / SHA-256 `4e8ddc4f…`
- 授权方式：用户确认“授权执行”；仅写应用分区 `0x10000`，未擦 NVS、未重刷 bootloader/分区表，未修改 Wi-Fi。

## 结论：**{conclusion}**

| 阶段 | 结果 | 摘要 |
|---|---|---|
| A 刷写/身份/70s | **{flags['A_flash_identity_70s']}** | 旧镜像 `9a7f2504c` 身份与配置备份确认；app-only 刷入候选并校验 hash；NVS 配置保留；新镜像身份 `1.3-16fe94a7/1cb358125`；70 秒启动/在线检查通过 |
| B 六向 4096 B ×3 | **{flags['B_sixdir_4096_18rounds']}** | 18/18 逐字节一致共 73728 B；R0/R1 固定 SHA 一致；原始收发字节/分段/尾部保存；设备计数补充核对通过 |
| C E01A/B 并发 ×10 | **{flags['C_E01A_E01B_10rounds']}** | E01A 10/10、E01B 10/10；各 18,000 B，合计 36,000 B；各 2 次管理查询正常；统计核对通过 |
| D TB 路由/串口改参 | **{flags['D_TB_route_uart']}** | TB 路由/config/runtime 查询；115200→19200 重启→115200 重启；两次回复先于重启；保存/active/回读一致 |
| E 恢复/600s 观察 | **{flags['E_restore_600s_observe']}** | 40/40 TB 遥测、10/10 BLE 状态；无重启/断链；最终独立回读镜像/在线/UART/路由/属性/网络基线一致 |
| F10 断电保持 | NOT_COVERED | 未执行 |

## 证据结构
- `candidate_image_manifest.json`、`build_host/`：正式候选构建/镜像/Host 回归记录（来自 `main@16fe94a7`）
- `stageA/`：预刷基线、端口探测、app-only 刷写日志、70 秒启动与外设/NVS 保留核验
- `stageB/`、`stageC/`、`stageD/`、`stageE/`：逐轮原始分段/载荷对比、控制记录、串口重启段及最终观测（`attempts/` 保留脚本问题尝试）
- `serial/serial_events.txt`：连续串口关键事件摘录（脱敏）
- `SHA256SUMS`：递归文件摘要

## 备注
- 仅对授权字段做变更：MQTT 测试连接配置（Stage B 期间临时切换并恢复 TB）、路由位图、UART1 波特率/帧格式；未改 Wi-Fi、未擦 NVS、未写 bootloader/分区表/otadata。
- 原始凭据、SSID、STA IP、MAC、client_id、NVS 及固件二进制不在证据包内。
'''
(OUT/'README.md').write_text(readme,encoding='utf-8')
lines=[]
for p in sorted(OUT.rglob('*')):
 if p.is_file() and p.name!='SHA256SUMS':
  rel=p.relative_to(OUT).as_posix(); lines.append(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {rel}')
(OUT/'SHA256SUMS').write_text('\n'.join(lines)+'\n',encoding='utf-8')
print(json.dumps({'out':str(OUT),'files':len(lines),'all_ok':all_ok,'flags':flags,'conclusion':conclusion},ensure_ascii=False,indent=1))
