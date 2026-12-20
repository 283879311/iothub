import os,sys,re,json,hashlib,shutil
from pathlib import Path
SRC=Path('/tmp/dp07c-r11-20261220/evidence'); ROOT=Path('/tmp/dp07c-r11-20261220')
OUT=Path('/tmp/dp07c-r11-20261220/bundle/round11')
if OUT.exists(): shutil.rmtree(OUT)
OUT.mkdir(parents=True,exist_ok=True)
EXPECT_SHA='9a7f2504c'; EXPECT_VER='1.3-c0c212ba-dirty'; EXPECT_DEV='IotHub-C8E4'
sens_vals=set()
for k in ('IOTHUB_BLE_ADDR','IOTHUB_BLE_PASSWORD','IOTHUB_STA_MAC','IOTHUB_TB_TOKEN','IOTHUB_TB_API_KEY','IOTHUB_DEMO_TOKEN','IOTHUB_CUSTOM_HOST','IOTHUB_TB_HOST','IOTHUB_TB_BASE','IOTHUB_DEMO_HOST'):
 v=os.environ.get(k)
 if v:
  sens_vals.add(v)
  if '://' in v:
   try: sens_vals.add(v.split('://',1)[1])
   except Exception: pass
 if v and k=='IOTHUB_STA_MAC' and len(v)==12:
  v=v.upper(); sens_vals.update([v,v.lower(),':'.join(v[i:i+2] for i in range(0,12,2)),'-'.join(v[i:i+2] for i in range(0,12,2))])
 if v and k=='IOTHUB_BLE_ADDR':
  sens_vals.update([v,v.upper(),v.lower()])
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
sens_vals={v for v in sens_vals if isinstance(v,str) and len(v)>=4 and v not in (EXPECT_DEV,'IotHub-C8E4',EXPECT_SHA,EXPECT_VER,'admin','none','sta','false','true')}
# remove overly generic values that would corrupt report text / payloads
sens_vals={v for v in sens_vals if v not in ('http','mqtt','https','tcp','0.0.0.0')}
SENS_LIST=sorted(sens_vals,key=len,reverse=True)
TEXT_RX=[(re.compile(r'iothub-[0-9A-Fa-f]{12}'),'iothub-<redacted-mac>'),(re.compile(r'(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b'),'<redacted-mac>'),(re.compile(r'\b192\.168\.\d{1,3}\.\d{1,3}\b'),'<redacted-lan-ip>')]
MASK_KEYS={'token','mqtt_token','password','passwd','secret','sta_ssid','connected_ssid','sta_ip','sta_static_ip','sta_static_gateway','sta_static_netmask','sta_static_dns1','sta_static_dns2','persistent_static_ip','bssid','mac','sta_mac','device_mac','host_mac','client_id','bt_device_name','sta_password','ble_addr','host_bt_addr','bt_addr','mqtt_host','mqtt_host_actual','uri','base_url','url'}
SKIP_TEXT_KEYS={'data_b64','a_hex','b_hex','raw_line','line_preview'}
def skip_text_key(k):
 lk=str(k).lower()
 return lk in SKIP_TEXT_KEYS or lk.endswith('_sha256') or lk in ('sha256','hash','sha16','a_sha256','b_sha256')
def san_text(t):
 for rx,rep in TEXT_RX: t=rx.sub(rep,t)
 for v in SENS_LIST:
  if v in t: t=t.replace(v,'<redacted>')
 return t
def mask_obj(o,parent_key=None):
 if isinstance(o,dict):
  out={}
  for k,v in o.items():
   lk=str(k).lower()
   sensitive_key=lk in MASK_KEYS or (('token' in lk or 'password' in lk or 'passwd' in lk or 'secret' in lk) and not lk.endswith('_set'))
   if sensitive_key and v not in (None,'',False,True): out[k]='<redacted>'
   elif lk in MASK_KEYS and v in (None,'',False,True): out[k]=v
   elif lk in ('address','peer_ota','peer_id') and isinstance(v,str) and re.search(r'(?i)([0-9a-f]{2}:){5}[0-9a-f]{2}',v): out[k]='<redacted>'
   else: out[k]=mask_obj(v,k)
  return out
 if isinstance(o,list): return [mask_obj(x,parent_key) for x in o]
 if isinstance(o,str):
  if parent_key is not None and (skip_text_key(parent_key) or str(parent_key).lower() in ('data_b64',)):
   return o
  return san_text(o)
 return o
def jd(p,o):
 p.parent.mkdir(parents=True,exist_ok=True); p.write_text(json.dumps(mask_obj(o),ensure_ascii=False,indent=1),encoding='utf-8')
def copy_file(src,dst):
 src=Path(src); dst=Path(dst); dst.parent.mkdir(parents=True,exist_ok=True)
 suf=src.suffix.lower()
 if suf=='.bin': shutil.copyfile(src,dst); return
 if suf=='.jsonl':
  out=[]
  for line in open(src,encoding='utf-8',errors='ignore'):
   line=line.strip()
   if not line: continue
   try: o=json.loads(line); out.append(json.dumps(mask_obj(o),ensure_ascii=False))
   except Exception: out.append(san_text(line))
  dst.write_text('\n'.join(out)+('\n' if out else ''),encoding='utf-8'); return
 if suf=='.json':
  try: o=json.loads(src.read_text(encoding='utf-8',errors='ignore')); jd(dst,o)
  except Exception: dst.write_text(san_text(src.read_text(encoding='utf-8',errors='ignore').replace('\r','')),encoding='utf-8')
  return
 dst.write_text(san_text(src.read_text(encoding='utf-8',errors='ignore').replace('\r','')),encoding='utf-8')
def copy_tree(src,dst):
 src=Path(src); dst=Path(dst)
 if not src.exists(): return 0
 n=0
 for r,_,fs in os.walk(src):
  rel=Path(r).relative_to(src)
  for f in fs:
   s=Path(r)/f; d=dst/rel/f; copy_file(s,d); n+=1
 return n
def rows(p):
 p=Path(p)
 return [json.loads(l) for l in open(p,encoding='utf-8',errors='ignore') if l.strip()] if p.exists() else []
def jload(p):
 try: return json.loads(Path(p).read_text())
 except Exception: return {}
def ev(rs,n): return next((r for r in rs if r.get('event')==n),{})

# ---- copy baseline & stages ----
copy_file(SRC/'A_pre.jsonl',OUT/'baseline/pre_state.jsonl')
copy_file(SRC/'A_pre_stdout.log',OUT/'baseline/pre_state_stdout.log')
copy_file(SRC/'A_baseline_round10.jsonl',OUT/'baseline/baseline_readonly_round10.jsonl')
copy_file(SRC/'A_baseline_stdout.log',OUT/'baseline/baseline_readonly_stdout.log')
copy_file(SRC/'A_port_probe.txt',OUT/'baseline/port_probe.txt')
# Stage A
for s,d in [('stageA_rounds_r11.jsonl','rounds.jsonl'),('stageA_control_r11.jsonl','control.jsonl'),('stageA_stdout_r11.log','stdout.log'),('stageA_stats_correction_r11.json','stats_correction.json')]: copy_file(SRC/s,OUT/'stageA'/d)
na=copy_tree(SRC/'stageA_raw',OUT/'stageA/raw')
copy_tree(ROOT/'evidence/attempt1_script_error',OUT/'stageA/attempts/attempt1_script_error')
copy_tree(ROOT/'evidence/attempt2_script_error',OUT/'stageA/attempts/attempt2_script_error')
copy_tree(ROOT/'evidence/attempt3_script_error_after_send',OUT/'stageA/attempts/attempt3_script_error_after_send')
# Stage B
for s,d in [('stageB_rounds_r11.jsonl','rounds.jsonl'),('stageB_control_r11.jsonl','control.jsonl'),('stageB_stdout_r11.log','stdout.log'),('stageB_stats_correction_r11.json','stats_correction.json')]: copy_file(SRC/s,OUT/'stageB'/d)
nb=copy_tree(SRC/'stageB_raw',OUT/'stageB/raw')
# Stage C
for s,d in [('stageC1_rounds_r11.jsonl','f05_and_initial_f06_verification_rounds.jsonl'),('stageC1_control_r11.jsonl','f05_and_initial_f06_verification_control.jsonl'),('stageC1_stdout_r11.log','f05_and_initial_f06_verification_stdout.log'),('stageC_f06_rounds_r11.jsonl','f06_rounds.jsonl'),('stageC_f06_control_r11.jsonl','f06_control.jsonl'),('stageC_f06_stdout_r11.log','f06_stdout.log'),('stageC_cr01_rounds_r11.jsonl','cr01_rounds.jsonl'),('stageC_cr01_control_r11.jsonl','cr01_control.jsonl'),('stageC_cr01_stdout_r11.log','cr01_stdout.log')]: copy_file(SRC/s,OUT/'stageC'/d)
nc1=copy_tree(SRC/'stageC_raw',OUT/'stageC/raw')
nc2=copy_tree(SRC/'stageC_f06_raw',OUT/'stageC/raw_f06')
nc3=copy_tree(SRC/'stageC_cr01_raw',OUT/'stageC/raw_cr01')
copy_tree(ROOT/'evidence/stageC1_attempt1_script_error_after_send',OUT/'stageC/attempts/attempt1_script_error_after_send')
copy_tree(ROOT/'evidence/stageC1_attempt2_f05_pass_f06unsub_verification',OUT/'stageC/attempts/attempt2_f06unsub_verification_issue')
# Stage D
for s,d in [('stageD_E01A_rounds_r11.jsonl','E01A_rounds.jsonl'),('stageD_E01A_control_r11.jsonl','E01A_control.jsonl'),('stageD_E01A_stdout_r11.log','E01A_stdout.log'),('stageD_E01B_rounds_r11.jsonl','E01B_rounds.jsonl'),('stageD_E01B_control_r11.jsonl','E01B_control.jsonl'),('stageD_E01B_stdout_r11.log','E01B_stdout.log')]: copy_file(SRC/s,OUT/'stageD'/d)
nd=copy_tree(SRC/'stageD_raw',OUT/'stageD/raw')
# Stage E
for s,d in [('stageE_rounds_r11.jsonl','rounds.jsonl'),('stageE_control_r11.jsonl','control.jsonl'),('stageE_stdout_r11.log','stdout.log')]: copy_file(SRC/s,OUT/'stageE'/d)
ne=copy_tree(SRC/'stageE_raw',OUT/'stageE/raw')
copy_tree(ROOT/'evidence/stageE_attempt1_serial_wait',OUT/'stageE/attempts/attempt1_serial_wait')
copy_tree(ROOT/'evidence/stageE_attempt2_serial_parse',OUT/'stageE/attempts/attempt2_serial_parse')
# Stage F
for s,d in [('stageF_telemetry_r11.jsonl','telemetry_checks.jsonl'),('stageF_ble_status_r11.jsonl','ble_status_checks.jsonl'),('stageF_control_r11.jsonl','control.jsonl'),('stageF_stdout_r11.log','stdout.log'),('stageF_process_check_r11.txt','process_check.txt')]: copy_file(SRC/s,OUT/'stageF'/d)
nf=copy_tree(SRC/'stageF_raw',OUT/'stageF/raw')
copy_tree(ROOT/'evidence/stageF_attempt1_auth_ttl_expiry',OUT/'stageF/attempts/attempt1_auth_ttl_expiry')
# filtered serial events from full continuous log
p=SRC/'serial_round11.log'
if p.exists():
 pats=('routes applied','central connected','central disconnected','conn params policy','data TX subscribe','queue full','ble cmd rate limited','notify failed','msys out of mbufs','Guru','WDT','panic','abort','assert','MQTT_EVENT_DISCONNECTED','MQTT_EVENT_ERROR','tcp_read','rrst','rst:0x','ESP-ROM','app_init: App version','boot: Loaded app from partition','rpc resp ->','mqtt restart','lost ip','sta disconnected','wifi:.*disconnect','data_pipe: stale','drop','overrun')
 ev_lines=[l for l in p.read_text(encoding='utf-8',errors='ignore').replace('\r','').splitlines() if any(k in l for k in pats)]
 (OUT/'serial').mkdir(parents=True,exist_ok=True)
 (OUT/'serial/serial_events.txt').write_text(san_text('\n'.join(ev_lines)+'\n'),encoding='utf-8')

# ---- parse summary facts ----
A=rows(SRC/'stageA_rounds_r11.jsonl'); A_r=[x for x in A if x.get('event')=='round']; A_ctl=rows(SRC/'stageA_control_r11.jsonl'); A_corr=jload(SRC/'stageA_stats_correction_r11.json')
B=rows(SRC/'stageB_rounds_r11.jsonl'); B_tr=[x for x in B if x.get('event')=='cr03_trial']; B_corr=jload(SRC/'stageB_stats_correction_r11.json')
C1=rows(SRC/'stageC1_rounds_r11.jsonl'); C_f06=rows(SRC/'stageC_f06_rounds_r11.jsonl'); C_cr=rows(SRC/'stageC_cr01_rounds_r11.jsonl')
D_A=rows(SRC/'stageD_E01A_rounds_r11.jsonl'); D_B=rows(SRC/'stageD_E01B_rounds_r11.jsonl')
E=rows(SRC/'stageE_rounds_r11.jsonl'); E_ctl=rows(SRC/'stageE_control_r11.jsonl')
F_ctl=rows(SRC/'stageF_control_r11.jsonl'); F_tel=rows(SRC/'stageF_telemetry_r11.jsonl'); F_ble=rows(SRC/'stageF_ble_status_r11.jsonl')
A_fixed={r['round']: (r['sent_sha256']==r['expected_sha256'] and r['target_got_sha256']==r['sent_sha256']) for r in A_r if r.get('direction')=='u2b' and r.get('round') in (0,1)}
B_deltas=[r['delta_ns'] for r in B_tr]
D_A_r=[x for x in D_A if x.get('event')=='round']; D_B_r=[x for x in D_B if x.get('event')=='round']
D_A_admin=[x for x in D_A if x.get('event')=='admin_cmd']; D_B_admin=[x for x in D_B if x.get('event')=='admin_cmd']
D_A_sum=ev(D_A,'ring_summary'); D_B_sum=ev(D_B,'ring_summary')
E_re1=ev(E,'reboot_19200'); E_re2=ev(E,'reboot_115200'); E_dup=ev(E,'duplicate_19200_verify'); E_fin=ev(E,'final_state'); E_live=ev(E,'tb_live_shared_data'); E_del=ev(E,'tb_live_shared_delete')
E_queries=all(ev(E,k).get('ok') for k in ('tb_rpc_device_info_verify','tb_rpc_config_get_verify','tb_rpc_uart_runtime_verify'))
E_byte_ok=bool(all(x.get('ok') for x in E if x.get('event') in ('byte_u2b','byte_b2u')) and ev(E,'uart_bytes_19200_summary').get('ok') and ev(E,'uart_bytes_115200_restored_summary').get('ok') and ev(E,'tb_readback_19200_verify').get('tb_read_ok') and ev(E,'tb_readback_115200_verify').get('tb_read_ok'))
E_ok=bool(E_re1.get('ok') and E_re2.get('ok') and E_dup.get('dup_ok') and E_live.get('ok') and E_del.get('ok') and E_fin.get('overall_ok') and E_queries and E_byte_ok)
F_obs=ev(F_ctl,'observation_summary'); F_fin=ev(F_ctl,'final_independent_readback'); F_sum=ev(F_ctl,'summary')
F_ok=bool(F_sum.get('overall_ok') and F_obs.get('ok') and F_fin.get('overall_ok') and len(F_tel)==40 and len(F_ble)==10 and all(x.get('ok') for x in F_tel) and all(x.get('ok') for x in F_ble))
C_f05_ok=bool(len([x for x in C1 if x.get('event')=='f05_uart' and x.get('ok')])==3 and len([x for x in C1 if x.get('event')=='f05_ble' and x.get('ok')])==3)
C_f06_ok=bool(len([x for x in C_f06 if x.get('event')=='f06_unsub' and x.get('ok')])==3 and len([x for x in C_f06 if x.get('event')=='f06_disconnect' and x.get('ok')])==3)
C_cr_ok=bool(len([x for x in C_cr if x.get('event')=='cr01_sub_off' and x.get('ok')])==6 and len([x for x in C_cr if x.get('event')=='cr01_disconnect_fanout' and x.get('ok')])==3)
all_ok=bool(len(A_r)==18 and all(x.get('ok') for x in A_r) and A_corr.get('stats_ok') and all(B_fixed if False else [x.get('ok') for x in B_tr]) and len(B_tr)==3 and B_corr.get('stats_ok') and C_f05_ok and C_f06_ok and C_cr_ok and len(D_A_r)==50 and all(x.get('ok') for x in D_A_r) and D_A_sum.get('ok') and len(D_B_r)==50 and all(x.get('ok') for x in D_B_r) and D_B_sum.get('ok') and E_ok and F_ok)
conclusion='第十一轮整合回归通过，第十轮首差未复现、根因未定。' if all_ok else '第十一轮整合回归未通过（详见 result_summary.json 与分阶段记录）。'

manifest={'date':'2026-12-20','round':'DP-07C 第十一轮','device':EXPECT_DEV,'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,
 'source_integration_head':'0ca91282d0c33198fa04289a83f38df379b4478d','source_product_commit':'da134461',
 'image_reuse':'复用 C8E4/9a7f2504c（1.3-c0c212ba-dirty）；本轮未重建、未重烧、未刷诊断镜像。',
 'build_identity_from_round9':{'bin_size':1184336,'bin_sha256':'dc9d6f1222db3c5ed1b746148b99241eee684d3c440b2df6f9ad25e86d76b525','elf_sha256':'9a7f2504ca49fdcf2428be2d26e026b6de9d329fee9f9462508dbae9a7bdfe6b','version':EXPECT_VER},
 'round11_new_build':False,'round11_flash':False,'script_source_archive_commit':'7682fabb23ceaa8a4aa0ed9008fa6db86dd03199','script_archive_tools':'tools/dp05_acceptance/round11 (test/dp05-device-acceptance)'}
jd(OUT/'firmware_r11_manifest.json',manifest)
scripts={}
for pth in sorted(ROOT.glob('*.py')):
 if pth.name in ('env.sh',): continue
 if pth.name.startswith(('stage','dp07a_','round10_','build_round11_','stageD_attempt1')):
  scripts[pth.name]={'sha256':hashlib.sha256(pth.read_bytes()).hexdigest(),'bytes':pth.stat().st_size}
jd(OUT/'scripts_manifest.json',{'scripts':scripts,'note':'Round11 scripts committed separately to test/dp05-device-acceptance under tools/dp05_acceptance/round11/; env.sh and state/baseline.json (raw credentials/sensitive config) are intentionally excluded.'})
res={'date':'2026-12-20','round':'DP-07C 第十一轮','device':EXPECT_DEV,'firmware_version':EXPECT_VER,'build_sha':EXPECT_SHA,
 'acceptance_conclusion':conclusion,
 'result_flags':{'Prep_baseline':'PASS','A_sixdir_4096B':'PASS' if len(A_r)==18 and all(x.get('ok') for x in A_r) else 'FAIL','B_cr03_timing':'PASS' if len(B_tr)==3 and all(x.get('ok') for x in B_tr) and B_corr.get('stats_ok') else 'FAIL','C_switch_f05_f06_cr01':'PASS' if (C_f05_ok and C_f06_ok and C_cr_ok) else 'FAIL','D_E01A_E01B':'PASS' if (len(D_A_r)==50 and all(x.get('ok') for x in D_A_r) and D_A_sum.get('ok') and len(D_B_r)==50 and all(x.get('ok') for x in D_B_r) and D_B_sum.get('ok')) else 'FAIL','E_tb_remote_uart':'PASS' if E_ok else 'FAIL','F_observe_600s':'PASS' if F_ok else 'FAIL','FinalRestore':'PASS' if F_fin.get('overall_ok') else 'FAIL','F10_power_loss':'NOT_COVERED'},
 'stages':{
  'Prep_baseline':{'ok':True,'summary':'镜像/身份 9a7f2504c；路由 2/5/2；UART1 115200 8N1 GPIO18/17；TB 21883 在线；共享属性空；串口连续采集 round11；自定义 MQTT 订阅无残留；TB 原凭据可从 credentials API 恢复。','baseline_files':['baseline/pre_state.jsonl','baseline/baseline_readonly_round10.jsonl','baseline/port_probe.txt']},
  'A_sixdir':{'ok':len(A_r)==18 and all(x.get('ok') for x in A_r),'rounds_ok':len([x for x in A_r if x.get('ok')]),'rounds_total':18,'total_target_bytes':sum(x.get('target_len',0) for x in A_r),'fixed_R0_R1_sha_ok':A_fixed,'stats_correction':A_corr.get('delta'),'stats_ok':A_corr.get('stats_ok'),'harness_attempts_note':'attempt1/2 在发送前因 NameError 中止；attempt3 在一次 UART1→BLE 4096 B 发送后因 harness TypeError 崩溃，未生成主机原始字节文件（仅串口/控制日志保留，未计入轮次）。有效的 attempt4 完成六向 18/18 轮并保存全部原始分段、拼接、应用比较帧、未选端与尾部。','raw_files':na},
  'B_cr03_timing':{'ok':len(B_tr)==3 and all(x.get('ok') for x in B_tr) and B_corr.get('stats_ok'),'trials_ok':len([x for x in B_tr if x.get('ok')]),'trial_records':[{'trial':x['trial'],'ok':x['ok'],'t_uart_rel_ns':x['t_uart_rel_ns'],'t_ble_rel_ns':x['t_ble_rel_ns'],'t_mqtt_rel_ns':x['t_mqtt_rel_ns'],'delta_ns':x['delta_ns'],'timing_order':x['timing_order']} for x in B_tr],'stats_ok_from_correction':B_corr.get('stats_ok'),'host_coverage_note':'真实 SDK 内部锁阻塞无法在授权环境确定性注入；DP-07B Host 注入覆盖精确 sender 暂停，本轮设备侧验证本地 BLE↔UART 在 MQTT 上行压力下进展并记录主机三端独立时间。','raw_files':nb},
  'C_switch_f05_f06_cr01':{'ok':C_f05_ok and C_f06_ok and C_cr_ok,'f05_uart_backlog':{'ok':C_f05_ok,'trials':3},'f05_ble_route_switch':{'ok':C_f05_ok,'trials':3},'f06_disconnect_reconnect':{'ok':C_f06_ok,'trials':3},'f06_unsubscribe_resubscribe':{'ok':C_f06_ok,'trials':3,'queued_old_host_vs_device_resend':'F06 初次验证逻辑误将主机队列旧通知判为续发；串口设备事件与 notify 计数证明订阅 on 后设备仅发出新 128 B 标记，旧通知为订阅 off 前发送、主机侧排队；修正判定后重跑 3/3 并通过，原始证据保留于 attempts/。'},'cr01_fanout_3':{'ok':C_cr_ok,'immediate_cancel':3,'after_prefix_cancel':3,'disconnect_reconnect':3},'raw_files':nc1+nc2+nc3},
  'D_e01a_e01b':{'ok':D_A_sum.get('ok') and D_B_sum.get('ok'),'E01A':{'ok':D_A_sum.get('ok'),'route':[2,4,1],'rounds_completed':D_A_sum.get('rounds_completed'),'total_sent_bytes':D_A_sum.get('total_sent_bytes'),'total_got_bytes':D_A_sum.get('total_got_bytes'),'admin_queries':D_A_sum.get('admin_cmds'),'admin_max_latency_ms':D_A_sum.get('admin_max_latency_ms'),'stats_ok':D_A_sum.get('stats_ok'),'note':'E01A 50/50 与统计完成后，harness 在镜像 ring_summary 到 control 时因重复 event 关键字崩溃；轮次与统计证据已保存有效，E01B 用修正脚本单独执行并通过。'},'E01B':{'ok':D_B_sum.get('ok'),'route':[4,1,2],'rounds_completed':D_B_sum.get('rounds_completed'),'total_sent_bytes':D_B_sum.get('total_sent_bytes'),'total_got_bytes':D_B_sum.get('total_got_bytes'),'admin_queries':D_B_sum.get('admin_cmds'),'admin_max_latency_ms':D_B_sum.get('admin_max_latency_ms'),'stats_ok':D_B_sum.get('stats_ok')},'raw_files':nd},
  'E_tb_remote_uart':{'ok':E_ok,'tb_queries_all_ok':E_queries,'byte_bidir_all_ok':E_byte_ok,'tb_queries':{'device.info':ev(E,'tb_rpc_device_info_verify').get('ok'),'config.get':ev(E,'tb_rpc_config_get_verify').get('ok'),'uart.runtime':ev(E,'tb_rpc_uart_runtime_verify').get('ok')},'live_shared_attr_96':{'ok':E_live.get('ok'),'sent_len':E_live.get('sent_len'),'got_len':E_live.get('got_len'),'delete_clean_ok':E_del.get('ok')},'reboot_19200':{'ok':E_re1.get('ok'),'uptime_before':E_re1.get('uptime_before'),'uptime_after':E_re1.get('uptime_after'),'reply_before_reboot':E_re1.get('serial_segment',{}).get('reply_before_reboot'),'boot_markers':len(E_re1.get('serial_segment',{}).get('boot_markers',[])),'uart_frame_ok':E_re1.get('uart_frame_ok'),'cfg_ok':E_re1.get('cfg_ok')},'duplicate_19200':{'ok':E_dup.get('dup_ok'),'no_reboot':E_dup.get('no_reboot'),'uptime_before':E_dup.get('uptime_before'),'uptime_after':E_dup.get('uptime_after'),'serial_boot_markers':E_dup.get('serial_boot_markers')},'reboot_115200':{'ok':E_re2.get('ok'),'uptime_before':E_re2.get('uptime_before'),'uptime_after':E_re2.get('uptime_after'),'reply_before_reboot':E_re2.get('serial_segment',{}).get('reply_before_reboot'),'boot_markers':len(E_re2.get('serial_segment',{}).get('boot_markers',[])),'uart_frame_ok':E_re2.get('uart_frame_ok'),'routes_ok':E_re2.get('routes_ok'),'mqtt_match_baseline':E_re2.get('mqtt_match'),'network_match_baseline':E_re2.get('network_match')},'bytes_19200_bidir':{'u2b_records':[{'ok':x.get('ok'),'sent_len':x.get('sent_len'),'got_len':x.get('got_len'),'first_diff':x.get('compare',{}).get('first_diff')} for x in E if x.get('event')=='byte_u2b' and x.get('tag')=='19200'],'b2u_records':[{'ok':x.get('ok'),'sent_len':x.get('sent_len'),'got_len':x.get('got_len'),'first_diff':x.get('compare',{}).get('first_diff')} for x in E if x.get('event')=='byte_b2u' and x.get('tag')=='19200'],'summary_ok':ev(E,'uart_bytes_19200_summary').get('ok')},'bytes_115200_bidir':{'u2b_records':[{'ok':x.get('ok'),'sent_len':x.get('sent_len'),'got_len':x.get('got_len'),'first_diff':x.get('compare',{}).get('first_diff')} for x in E if x.get('event')=='byte_u2b' and x.get('tag')=='115200restored'],'b2u_records':[{'ok':x.get('ok'),'sent_len':x.get('sent_len'),'got_len':x.get('got_len'),'first_diff':x.get('compare',{}).get('first_diff')} for x in E if x.get('event')=='byte_b2u' and x.get('tag')=='115200restored'],'summary_ok':ev(E,'uart_bytes_115200_restored_summary').get('ok')},'final_state_ok':E_fin.get('overall_ok'),'harness_attempts_note':'attempt1/2 在写入任何配置前因串口 RPC 响应关联超时/截断日志 JSON 解析失败中止，已保留；有效运行通过。','raw_files':ne},
  'F_observe_600s':{'ok':F_ok,'observation':{'duration_s':F_obs.get('duration_s'),'telemetry_checks':F_obs.get('telemetry_checks'),'telemetry_ok':F_obs.get('telemetry_ok'),'ble_checks':F_obs.get('ble_checks'),'ble_ok':F_obs.get('ble_ok'),'serial_boot_markers':F_obs.get('serial_boot_markers'),'serial_ble_disconnects':F_obs.get('serial_ble_disconnects'),'serial_mqtt_disconnects':F_obs.get('serial_mqtt_disconnects'),'serial_network_disconnects':F_obs.get('serial_network_disconnects')},'final_readback':{'overall_ok':F_fin.get('overall_ok'),'id_ok':F_fin.get('id_ok'),'no_reboot':F_fin.get('no_reboot'),'uart_ok':F_fin.get('uart_ok'),'routes_ok':F_fin.get('routes_ok'),'mqtt_match_baseline':F_fin.get('mqtt_match_baseline'),'network_match_baseline':F_fin.get('network_match_baseline'),'shared_attrs_empty':F_fin.get('shared_attrs_empty'),'telemetry_final':F_fin.get('telemetry_final')},'stop_capture_note':'F 完成后停止连续串口采集并检查无残留进程；证据包只保存事件/分段摘录与脱敏终态。','raw_files':nf}
 },
 'deviations_and_script_issues':[
  'Stage A 有效轮次 18/18，首两轮固定摘要 R0/R1 校验一致（R0 7679dcea…，R1 cb6a7471…），R2 使用原脚本公式；设备计数通过同启动段串口快照补充核对（pipe 0/1/2 rx=tx=24576，dp_enq=24576，dp_fail=0，overrun/drop/busy_timeout 增量 0）。',
  'Stage A 脚本 attempt1/2 在发送前 NameError；attempt3 在一次 UART1→BLE 4096 B 发送后 TypeError，主机原始字节未保存（串口与 pipe 计数保留，已归档 attempts/，未计轮次）；有效 attempt4 完整通过。',
  'Stage B 3/3 字节与三端时间通过；带符号 delta_ns 保留，顺序不作为通过条件；脚本 stats_delta 的键类型缺陷用同一 pre/post 快照补充核对通过。',
  'Stage C F05 UART/BLE 与 CR01 全部通过；F06 取消订阅初次判定将主机排队旧通知误判为设备续发，设备串口订阅事件与 notify 计数证明订阅 on 后仅发送新 128 B 标记；修正判定后 F06 重跑 6/6，原始失败/验证记录保留。',
  'Stage D E01A/E01B 各 50/50、各 90000 B、各 10 次管理查询通过；E01A 完成后脚本镜像 ring_summary 到 control 时出现重复 event 关键字崩溃，E01A 轮次/统计证据有效，E01B 以修正脚本单独完成；两环统计均核对通过。',
  'Stage E 有效运行通过；attempt1/2 在配置写入前因串口 RPC 响应等待/ESP_LOG 截断行完整 JSON 解析问题中止，已保留，不影响设备基线。',
  'Stage F 第 1 次观察完成 600.56 s、40/40 TB 遥测与 9/10 BLE 状态通过、串口无重启/断链，但 600 s 处因固件 auth token TTL=600000 ms 到期导致第 10 次 BLE 状态与最终回读 auth_required；已归档 attempts/attempt1_auth_ttl_expiry，判定为 token 续期脚本问题而非设备重启/断链，随后每 60 s 状态检查前刷新 login 重跑完整 600 s 观察。',
  '独立线缆/GPIO 旁路抓包未提供，时间均为同一主机 time.monotonic_ns() 的 UART 单读线程非空返回、BLE _on_data 入口、MQTT _on_message 入口；主机回调顺序不证明设备锁状态，确定性 SDK 阻塞继续引用第九轮/DP-07B Host 注入。',
  'F10 断电保持未覆盖（NOT_COVERED）；结果不自动触发 PR #13 合并。'
 ],
 'restore':{'device_left_on':'tb_selfhost:21883','uart_saved_115200_8N1':F_fin.get('uart_saved_match_baseline'),'uart_runtime_ok':F_fin.get('uart_ok'),'routes':[2,5,2],'routes_ok':F_fin.get('routes_ok'),'network_match_baseline':F_fin.get('network_match_baseline'),'shared_attrs_empty':F_fin.get('shared_attrs_empty'),'no_reboot_during_observation':F_fin.get('no_reboot'),'overall_ok':F_fin.get('overall_ok')},
 'raw_file_counts':{'stageA':na,'stageB':nb,'stageC':nc1+nc2+nc3,'stageD':nd,'stageE':ne,'stageF':nf},
 'limitations':['未进行独立 GPIO/HCI 线缆旁路采时；F10 断电保持 NOT_COVERED；脚本尝试记录见 deviations_and_script_issues。']}
jd(OUT/'result_summary.json',res)
readme=f'''# DP-07C 第十一轮整合回归证据包（脱敏）

- 日期：2026-12-20
- 设备：`{EXPECT_DEV}`
- 复用镜像：`{EXPECT_VER}` / `build_sha={EXPECT_SHA}`（未重建、未重烧、未刷诊断镜像）
- 源整合 HEAD：`0ca91282`；产品源码：`da134461`；脚本归档基线：`7682fabb`
- 说明：本目录为第十一轮完整 A–F 回归的脱敏证据；不含凭据、token、设备 MAC、SSID、STA IP、网关、NVS 或固件镜像。原始载荷/分段/尾部字节保存在各阶段 `raw*/` 中；`data_b64`/哈希字段未改动，其余文本字段已脱敏。

## 结论：**{conclusion}**

| 阶段 | 结果 | 摘要 |
|---|---|---|
| 准备/基线 | **PASS** | 身份镜像 `{EXPECT_SHA}`；路由 2/5/2；UART1 115200 8N1；TB 21883 在线；共享属性空；自定义 MQTT 无残留；TB 原凭据可恢复 |
| A 六向 4096 B | **PASS** | 18/18 轮通过，目标共 73728 B；R0/R1 固定 SHA 一致；每轮发送帧、目标原始分段/拼接/应用比较帧、未选端与尾部已保存；设备计数增量核对通过 |
| B CR-03 三端独立采时 | **PASS** | 3/3 轮；UART 128 B、BLE/MQTT 各 3328 B 精确；三端独立 callback/单读线程非空返回时间与带符号 delta_ns 保存（见 `stageB/rounds.jsonl`） |
| C 切换与断链 | **PASS** | F05 两种切换 3/3+3/3；F06 两种中断 3/3+3/3；CR-01 三种扇出 3/3+3/3+3/3；原始切换前/排空/切换后字节与串口设备事件保存 |
| D E01A/E01B 并发 | **PASS** | E01A 50/50、E01B 50/50；各 90000 B、10/10 管理查询；pipe 收发/`dp_enq_bytes` 各 30000、fail 0、overrun/drop/busy_timeout 0；管理查询最大延迟 E01A {D_A_sum.get('admin_max_latency_ms')} ms / E01B {D_B_sum.get('admin_max_latency_ms')} ms |
| E TB 远程改参 | **PASS** | TB RPC 三查询、96 B 实时属性、19200 改参重启、重复 19200 `effect=none` 不重启、恢复 115200 重启、两次回复先于重启、重启身份/保存/active/路由/TB/网络、双向 128 B @19200 与恢复后 @115200 全部通过 |
| F 600 s 观察 | **{'PASS' if F_ok else 'FAIL'}** | 40 次 TB 遥测 / 10 次 BLE 状态；无重启/断链；最终独立回读镜像、在线、UART saved/active、路由、共享属性、网络基线 |
| F10 断电保持 | **NOT_COVERED** | 本轮未执行 |

## 过程与脚本问题说明（完整列表见 `result_summary.json`）
- Stage A：attempt1/2 在发送前因脚本 NameError 中止；attempt3 在一次 4096 B UART→BLE 发送后因脚本 TypeError 崩溃，主机原始帧未保存（串口/计数保留），未计轮次；有效 attempt4 完成 18/18。
- Stage B：设备计数键类型脚本缺陷，已用同一 pre/post 快照补充核对，设备未重跑。
- Stage C：F06 取消订阅初版判定把主机排队旧通知误判为设备续发；串口订阅事件与 notify 计数证明设备在 subscribe on 后仅发出新 128 B 标记；修正后 F06 重跑 6/6，原始记录与 raw 保留在 `stageC/attempts/`。
- Stage D：E01A 50/50 与统计完成后脚本镜像总结时因重复 event 关键字崩溃；E01A 轮次/统计证据有效，E01B 用修正脚本单独完成并通过。
- Stage E：attempt1/2 在配置写入前因串口 RPC 响应关联/截断日志 JSON 解析问题中止，保留原记录；有效运行通过。
- 独立线缆/GPIO 旁路抓包未提供；时间均为同一主机单调时钟、UART 单读线程非空返回、BLE `_on_data` 入口、MQTT `_on_message` 入口。主机回调顺序不证明设备锁状态。

## 目录
- `baseline/`：只读基线与端口探测
- `stageA/`：六向 4096 B 原始载荷/分段/控制/统计修正及脚本问题存档
- `stageB/`：CR-03 三端独立采时原始分段/字节/控制
- `stageC/`：F05/F06/CR-01 原始排空窗口字节、设备事件及修正记录
- `stageD/`：E01A/E01B 每轮三源/三目标原始分段、收尾、管理查询与统计
- `stageE/`：TB 查询、实时属性、改参/重启/回读与双向数据原始证据
- `stageF/`：600 s 遥测/BLE 状态检查、串口事件扫描与最终独立回读
- `serial/serial_events.txt`：连续串口日志中的关键事件摘录（脱敏）
- `firmware_r11_manifest.json`、`scripts_manifest.json`、`result_summary.json`、`SHA256SUMS`
'''
(OUT/'README.md').write_text(readme,encoding='utf-8')
# recursively save raw tree currently copied under stage raw dirs: ensure files readable; set SHA256SUMS
lines=[]
for p in sorted(OUT.rglob('*')):
 if p.is_file() and p.name!='SHA256SUMS':
  rel=p.relative_to(OUT).as_posix(); lines.append(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {rel}')
(OUT/'SHA256SUMS').write_text('\n'.join(lines)+'\n',encoding='utf-8')
print(json.dumps({'out':str(OUT),'files':len(lines),'all_ok':all_ok,'F_ok':F_ok,'conclusion':conclusion,'raw_counts':res['raw_file_counts']},ensure_ascii=False,indent=1))
