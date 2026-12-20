import json,hashlib,sys,re
from pathlib import Path
OUT=Path('/tmp/dp06b-r5/bundle/round5'); SRC=Path('/tmp/dp06b-r5/evidence')
rows=[json.loads(l) for l in open(SRC/'r5_long_session.jsonl') if l.strip()]
def ev(name): return next((r for r in rows if r.get('event')==name),{})
phase1=ev('phase1_64B'); p2=ev('phase2_summary'); pd=ev('planned_disconnect'); pv=ev('post_session_verify'); summ=ev('summary')
mg=[r for r in rows if r.get('event')=='mgmt']; s4=[r for r in rows if r.get('event')=='sample4096']
diag=json.loads((OUT/'phase_r5_diag_epochs.json').read_text())
conns=[c for c in diag.get('connection_events',[]) if c.get('event')=='disconnected']
long_conn=max(conns,key=lambda x:x.get('duration_ms',0)) if conns else {}
policy=diag.get('policy_events',[])
final_state=json.loads(open(SRC/'final_state_r5.jsonl').read().strip()) if (SRC/'final_state_r5.jsonl').exists() else {}
result={
 'date':'2026-12-20','round':'DP-06B','device':'IotHub-C8E4','firmware':'1.3-ae607a1f-dirty','build_sha':'15930a89a',
 'source_base_commit':'ae607a1ffdff50f2bf6cc646704c36a05be1ec00',
 'local_patches':['DP-05AB-ae607a1f.patch','DP-06A-on-350f3752c.patch','DP-06B-on-a86e6ce8f.patch'],
 'bin_size':1183552,'bin_sha256':'19f0c15e35a074ab13aa232e8dbb4c87bfadfaec36335419f8d4f9e23ce41dd4','elf_sha256':'15930a89adebd752130c7dc295916fdf9044d25a47e6b6bbeb025607172f5113',
 'stages':{
  'A':'PASS (15930a89a identity; DHCP/GOT_IP; MQTT TB 21883 connected; 70s boot clean; original route 2/5/2, UART 115200 8N1, TB config preserved)',
  'D3_long_session':'PASS under current host params 50ms/0/6000ms: single physical BLE connection host t_zero elapsed 1802.975s (device duration_ms=1808355); 60s silence PASS; UART->BLE 64B/s 598 samples 38272B exact over 597.004s with 598 notifications and zero GATT commands; 22/22 management commands success (max 1813.8ms during data); 11/11 4096B samples exact (9 with concurrent mgmt all success); final identity/4096 exact tail0; planned host disconnect reason 0x213; no idle terminate/unexpected disconnect/reconnect/reboot; pipe1 tx=83328=38272+11*4096, drop=0 busy_timeout=0; ble_tx deferred=53 partial=25 resumed=53.',
  'D3_original_trigger':'NOT_COVERED: current host initial params 50ms/0/6000ms differ from Round2 45ms/0/420ms; bluez remove did not restore; adapter reset not performed due other active LE connection. No active param-update events observed; original 45/420 trigger not directly reproduced. See phase_r5_environment_override.md.',
  'Data_regression':'PASS: 4096B x11 byte-exact; 64B x598 byte-exact; no missing/duplicate/extra; MQTT/network stayed online; no notify failed/msys out of mbufs/queue full.',
  'G':'PASS: post-session verify and final_verify_r5 overall_ok=true; build_sha 15930a89a, partition ota_0 valid used 1183552, TB selfhost 21883 connected, UART 115200 8N1, routes 2/5/2, loopback false, network selected match pre; MQTT telemetry fresh (age 8.9s).'
 },
 'connection_events':conns,'policy_events':policy,'idle_events':diag.get('idle_events',[]),'param_update_events':diag.get('param_update_events',[]),
 'long_session_summary':{'host_t_zero_to_disconnect_s':pd.get('t_zero_elapsed'),'host_conn_uptime_s':pd.get('uptime_conn'),'device_connection_duration_ms':long_conn.get('duration_ms'),'device_disconnect_reason':long_conn.get('reason'),'mgmt_count':len(mg),'mgmt_ok':sum(1 for r in mg if r['ok']),'mgmt_max_latency_ms':max([r['latency_ms'] for r in mg],default=0),'sample4096_count':len(s4),'sample4096_ok':sum(1 for r in s4 if r['ok']),'phase1_samples':phase1.get('samples_sent'),'phase1_bytes':phase1.get('sent_bytes'),'phase1_notifs':phase1.get('notif_count'),'final_tail_bytes':pd.get('final_tail_bytes')},
 'final_state':{'info_ok':final_state.get('info_ok'),'overall_ok':final_state.get('overall_ok'),'uptime_ms':final_state.get('uptime_ms'),'reset_reason':final_state.get('reset_reason'),'mqtt_ok':final_state.get('mqtt_ok'),'uart_ok':final_state.get('uart_ok'),'routes_ok':final_state.get('routes_ok'),'network_selected_match_pre':final_state.get('network_selected_match_pre'),'tb_latest_age_s':final_state.get('tb_latest_age_s')},
 'observation':'30-minute single-connection session itself provides online MQTT/BLE observation; no separate 10-minute observation required.'
}
(OUT/'result_summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=1))
readme=f'''# DP-05 第五轮 / DP-06B 真机验收证据包（脱敏）

- 日期：2026-12-20 上午
- 设备：`IotHub-C8E4`
- 部署镜像：`1.3-ae607a1f-dirty` / `build_sha 15930a89a` / BIN 1,183,552 B / SHA-256 `19f0c15e…`
- 源码：`ae607a1f` + 本地未提交 DP-05AB/DP-06A/DP-06B 增量补丁；原工作区/生产源码未改；未合 main
- 说明：本目录为 DP-06B 追加脱敏证据，不含凭据/token/设备 MAC/SSID/STA IP/网关/NVS；前四轮证据保留在证据分支根目录及 `round2/`–`round4/`。

## 结果摘要

| 阶段 | 结果 | 摘要 |
|---|---|---|
| A | **PASS** | 身份 `1.3-ae607a1f-dirty/15930a89a`，DHCP/GOT_IP、TB 21883 连接；70 s 启动干净；原配置（路由 2/5/2、UART 115200 8N1、TB 参数）保持 |
| D3 长连接（当前环境） | **PASS** | 同一物理 BLE 连接：宿主 t_zero 至计划断开 **1802.975 s**（设备日志 `duration_ms=1808355`）；60 s 静默后身份查询成功；598×64 B（38,272 B）连续通知逐字节一致（598 条通知，597 s 无 GATT 命令）；22/22 管理命令成功（突发期间最大 1813.8 ms）；11/11 4096 B 样本逐字节一致；计划断开 `0x213`；无 idle terminate/意外断链/重连/重启 |
| 数据/串口统计 | **PASS** | `pipe[0] rx=pipe[1] tx=83328=38272+11×4096`，`pipe[1] drop=0 busy_timeout=0`；`ble_tx deferred=53 partial=25 resumed=53`；无 `notify failed`/`msys out of mbufs`/`queue full`/Guru/WDT |
| 配置恢复/复核 | **PASS** | 测试未改配置；post-session 与最终 `final_verify_r5` 均确认 TB selfhost 21883 connected、UART 115200 8N1、路由 2/5/2、loopback=false、网络选中字段未变、`ota_0 valid`、uptime 单调无复位 |
| **环境差异** | **NOT_COVERED（原触发条件）** | 当前主机初始连接参数为 `itvl_us=50000 lat=0 sup=6000ms`，第二轮参考为 `45ms/0/420ms`；`bluetoothctl remove` 缓存清除后仍为 50/6000；主机另有活动 LE 连接，未 reset `hci0`。原始 45/420 触发窗口未直接复现，详见 `phase_r5_environment_override.md` |

## 说明

- 本次 `mqtt`/`uart`/路由/协议实现未改，测试保持原路由 2/5/2，仅通过 UART1→BLE 原始字节发送样本，未使用 BLE DATA 写入探针，未向 broker 注入测试命令。
- 主机栈：BlueZ 5.72、kernel 7.0.0-44-generic、bleak 3.0.2、paho-mqtt 2.1.0、pyserial 3.5；适配器/端口标识脱敏见 `host_env.txt`、`port_probe.txt`。
- 失败/环境尝试保留：`phase_r5_host_param_probe.jsonl`（移除 BlueZ 设备缓存后 50/6000）、`phase_r5_environment_override.md`；未自动重连或修改主机适配器状态。
- 文件：`firmware_r5_manifest.json`、`host_env.txt`、`phase_a_r5_pre_config.json`、`phase_a_r5_boot_ok.txt`、`phase_a_r5_status_a03.jsonl`、`phase_r5_long_session.jsonl`、`phase_r5_long_phase1_notifications.jsonl`、`phase_r5_long_stdout.log`、`phase_r5_diag_epochs.json`、`phase_r5_serial_events.txt`、`phase_r5_host_param_probe.jsonl`、`phase_r5_environment_override.md`、`phase_g_r5_final_state.jsonl`、`result_summary.json`、`SHA256SUMS`。
'''
(OUT/'README.md').write_text(readme,encoding='utf-8')
lines=[]
for p in sorted(OUT.iterdir()):
    if p.name=='SHA256SUMS' or not p.is_file(): continue
    lines.append(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}')
(OUT/'SHA256SUMS').write_text('\n'.join(lines)+'\n')
print('FINALIZED_R5',json.dumps({'pd':pd,'long_conn':long_conn,'mgmt':len(mg),'mgmt_ok':sum(1 for r in mg if r['ok']),'samples':len(s4),'samples_ok':sum(1 for r in s4 if r['ok']),'final':result['final_state']},ensure_ascii=False))
