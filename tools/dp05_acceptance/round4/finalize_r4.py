import json,hashlib,sys,os
from pathlib import Path
OUT=Path('/tmp/dp06a-r4/bundle/round4'); SRC=Path('/tmp/dp06a-r4/evidence')
obs_rows=[json.loads(l) for l in open(SRC/'phase_g_observation.jsonl') if l.strip()] if (SRC/'phase_g_observation.jsonl').exists() else []
obs_sum=[r for r in obs_rows if r.get('event')=='observation_summary']
obs=obs_sum[-1] if obs_sum else {}
result={
 'date':'2026-12-20','round':4,'device':'IotHub-C8E4','firmware':'1.3-ae607a1f-dirty','build_sha':'a86e6ce8f',
 'source_base_commit':'ae607a1ffdff50f2bf6cc646704c36a05be1ec00',
 'local_patches':['DP-05AB-ae607a1f.patch (Round3)','DP-06A-on-350f3752c.patch (Round4)'],
 'bin_size':1183504,
 'bin_sha256':'bd77dd72f1874452780f0e0801a00a32688b31319270535122aeecea32f692e9',
 'elf_sha256':'a86e6ce8fac6e739f0ff42351cad3941715484a555a5fe8c963fa240867d7c18',
 'stages':{
  'A':'PASS (a86e6ce8f identity; DHCP/GOT_IP; MQTT TB 21883 connected; 70s boot clean; pre-config preserved)',
  'F01':'PASS (MTU256; MQTT->BLE 4096B 30/30; UART->BLE 4096B 30/30; BLE->MQTT 4096B 10/10; BLE->UART 4096B 10/10; per-notification time/len/sha recorded; first_diff=None; no tail/other-port bytes; F01 30+30 pipe1 tx delta 245760=60*4096 drop=0 busy_timeout=0; ble_tx deferred=441 partial=26 resumed=441)',
  'F05_F06':'PASS (F05 UART backlog 3/3 prefix-only; F05 BLE prefix route switch 3/3; F06 disconnect 3/3 old=0 new128 exact; F06 unsubscribe/resub retest 3/3 quiet old=0 new128 exact with serial subscribe off/on confirmation; initial unsubscribe harness failure preserved and explained by queued pre-off notifications)',
  'E02':'PASS (UART->BLE 8192B burst 3/3: received 5304/5312/5810, drops allowed; management commands during burst 1/trial all OK latency 2452/2345/2853ms; after burst 3/trial all OK 750-1012ms; recovery marker 256B exact; no old bytes/reboot; pipe0 overrun delta 8150 matches total drop)',
  'E01':'PASS (E01A 100/100 + E01B 100/100; 180000B/ring zero loss/extra; MQTT target 60000B/300msgs per ring DUP=0 unique mids 1..300; dp_enq_bytes delta 60000 each; admin 20/ring all OK max 723.9/796.4ms)',
  'UART_MQTT':'PASS (115200 MQTT->UART 10/10 and UART->MQTT 10/10; 9600 both dirs 10/10; reboot/restore 115200 8N1 PASS; routes 2/5/2; custom MQTT connected)',
  'G':f"RESTORE PASS (TB selfhost/21883/original token, UART 115200 8N1, routes 2/5/2, loopback false, network selected unchanged, TB shared test attrs cleaned); 10-min observation: {json.dumps(obs,ensure_ascii=False)}"
 },
 'defects_notes':[
  'D5 round4 verification: PASS — MQTT->BLE and UART->BLE 4096B each 30/30 exact; no notify failed/msys out of mbufs/GATT Insufficient Resource observed; E02 management commands during 8192B burst succeeded; ble_tx deferred/partial/resumed diagnostics recorded.',
  'D3 (BLE long connection) not in Round4 scope; E01 harness still reconnects ~18s; 30-min no-reconnect test pending DP-06B.',
  'D4 ThingsBoard v1 RPC separate; not retested; remains NOT_COVERED.',
  'Harness notes: r4_01 hit 180s outer timeout after M2B/U2B 30/30 + B2M 5/5 (partial preserved; B2M completed separately 10/10); initial B2U attempt used wrong route mask 0,2,0 (harness error) then corrected 0,1,0 10/10; initial F06 unsubscribe test counted late queued pre-off notifications as post-resub (serial debug/retest passed 3/3); O1 not reproduced (MQTT->UART 4096B 115200 10/10).'
 ],
 'serial_epoch0_summary':{'ble_tx':{'deferred':513,'partial':46,'resumed':506},'pipe0':{'rx':301034,'peak':8,'overrun':8150,'tx':211776,'drop':512,'busy_timeout':0},'pipe1':{'rx':230592,'peak':1,'overrun':0,'tx':423783,'drop':12547,'busy_timeout':0},'pipe2':{'rx':351424,'peak':4,'overrun':0,'tx':226496,'drop':0,'busy_timeout':0},'resets':'two planned SW_CPU_RESET for UART 9600 and restore 115200; no Guru/WDT/notify failed/msys out of mbufs'},
 'restore':'PASS: MQTT tb_selfhost 139.9.93.245:21883 TLS=false token_set=true connected=true; UART 115200 8N1 saved=active; routes 2/5/2 saved=effective loopback=false mqtt_exclusive=false; TB shared test attrs deleted HTTP 200 SHARED_SCOPE=[]; network selected preserved.',
 'observation':obs
}
(OUT/'result_summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=1))
def fmt_obs(obs):
    if not obs: return 'OBSERVATION_PENDING'
    return f"**{'PASS' if obs.get('ok') else 'FAIL'}** — {obs.get('duration_s')} s 窗口：ThingsBoard telemetry 轮询 {obs.get('tb_polls')} 次（all_200={obs.get('tb_all_200')}），最新时间戳单调={obs.get('tb_ts_monotonic')}（{obs.get('tb_latest_first_ms')} → {obs.get('tb_latest_last_ms')} ms，最大相邻更新间隔 {round((obs.get('tb_max_gap_ms') or 0)/1000,1)} s，continuous_ok={obs.get('tb_continuous_ok')}）；BLE 状态采样 {obs.get('ble_samples')} 次全成功={obs.get('ble_all_ok')}，uptime 单调={obs.get('ble_uptime_monotonic')}，reset_reasons={obs.get('reset_reasons')}，mqtt_connected_all={obs.get('mqtt_connected_all')}，network_connected_all={obs.get('network_connected_all')}；无异常断线/重启（`phase_g_r4_observation.jsonl`）。"
obs_txt=json.dumps(obs,ensure_ascii=False)
readme=f'''# DP-05 第四轮 DP-06A 真机验收证据包（脱敏）

- 日期：2026-12-20 上午
- 设备：`IotHub-C8E4`
- 部署镜像：`1.3-ae607a1f-dirty` / `build_sha a86e6ce8f` / BIN 1,183,504 B / SHA-256 `bd77dd72…`
- 源码：`ae607a1f` + 本地未提交增量补丁 DP-05AB + DP-06A（原工作区/生产源码未改；未合 main）
- 说明：本目录为第四轮追加脱敏证据，不含凭据/token/设备 MAC/SSID/STA IP/网关/NVS；第一至三轮证据保留在证据分支根目录、`round2/`、`round3/`。

## 结果摘要

| 阶段 | 结果 | 摘要 |
|---|---|---|
| A | **PASS** | 身份 `1.3-ae607a1f-dirty/a86e6ce8f`；DHCP/GOT_IP、MQTT TB 21883 连接；70 s 启动无异常；原配置保持 |
| F01 | **PASS** | MTU=256；MQTT→BLE 4096 B 30/30、UART→BLE 4096 B 30/30、BLE→MQTT 10/10、BLE→UART 10/10；逐字节一致、首差无、收尾/未选端 0；每通知时间/长度/SHA 留存；30+30 阶段 `pipe[1] tx=245760=60×4096, drop=0, busy_timeout=0`，`ble_tx deferred=441 partial=26 resumed=441` |
| F05/F06 | **PASS** | F05 UART 积压切路由 3/3 仅旧前缀；F05 BLE 前缀切路由 3/3（旧后缀不投新目标）；F06 断链重连 3/3 旧 0/新 128 精确；F06 取消/恢复订阅复测 3/3（静默期旧字节 0、新 128 精确；串口确认 subscribe off/on） |
| E02 | **PASS** | UART→BLE 8192 B 突发 3/3：实收 5304/5312/5810 B（允许丢弃，`pipe[0] overrun` 8150 B 对应总差），突发期间及之后管理命令全部成功（during 延迟 2452/2345/2853 ms，after 750–1012 ms，完整回包）；恢复 256 B 精确，无旧字节/重启 |
| E01 | **PASS** | E01A/E01B 各 100 轮、每轮 3×600 B，零缺失/零多余；每环 MQTT 目标 60,000 B/300 条、DUP=0、mid 唯一，`dp_enq_bytes` 增量 60,000 B；20 次管理命令/环全部成功（最大 723.9/796.4 ms） |
| UART↔MQTT | **PASS** | 115200 与 9600 双向 4096 B 各 10/10 逐字节一致；9600 改参/重启/恢复 115200 8N1 通过；路由 2/5/2、自定义 MQTT 连接恢复 |
| G | **PASS** | 原 MQTT `tb_selfhost:21883`/原 token、UART 115200 8N1、路由 2/5/2、loopback=false、网络选中字段恢复并核验；TB 测试共享属性清理；10 分钟在线观察见下 |

10-minute observation summary: {obs_txt}

## 说明与尝试记录

- **D5 复验通过**：第四轮未再出现 `notify failed rc=0x6`、`msys out of mbufs` 或 BLE GATT `Insufficient Resource`；Ble 通知按 `253+3 B` 分片（32 条/4096 B 块消息），全部逐字节到达；`ble_tx` deferred/partial/resumed 与 `pipe[1]` 统计已按启动段留存（`phase_r4_diag_epochs.json`）。
- **脚本/尝试保留**：`r4_01_ble_long` 外层命令 180 s 超时前已完成 M2B/U2B 30/30 与 BLE→MQTT 5/5（超时后补完 10/10）；`r4_01b` 中首次 BLE→UART 使用错误路由位图 `(0,2,0)` 的失败尝试保留，修正为 `(0,1,0)` 后 10/10；`r4_02` 首次取消/恢复订阅判据把 BlueZ 排队的旧在途通知计入恢复后字节，经 `debug_f06_unsub` 与串口 off/on 时序确认后，`r4_02b` 复测 3/3 通过。
- **独立项**：D3 BLE 长连接 30 分钟无主动重连测试属于 DP-06B，本轮未执行（E01 仍按约 18 s 重连规避）；D4 ThingsBoard v1 RPC 未重测，仍 `NOT_COVERED`；O1（Round3 首轮 4082 B）本轮未复现。
- **串口错误扫描**：仅 E02 过载期间出现 `queue full (port 0)`（8,150 B 溢出，允许）；两次 `SW_CPU_RESET` 为 9600 改参与恢复 115200 的计划重启；无 Guru/WDT/新异常复位。

## 文件

- `firmware_r4_manifest.json`、`port_probe.txt`、`phase_a_r4_pre_config.json`、`phase_a_r4_boot_ok.txt`、`phase_a_r4_status_a03.jsonl`
- `phase_r4_switch_custom.jsonl`
- `phase_r4_f01_m2b_u2b.jsonl`、`phase_r4_f01_b2m_and_route_error_attempt.jsonl`、`phase_r4_f01_b2u.jsonl`
- `phase_r4_f05_f06.jsonl`、`phase_r4_f06_unsub_debug.jsonl`、`phase_r4_f06_unsub_retest.jsonl`、`phase_r4_f06_unsub_serial_window.txt`
- `phase_r4_e02_mgmt.jsonl`
- `phase_r4_e1a.jsonl`、`phase_r4_e1b.jsonl`、`phase_r4_puback_epoch0.jsonl`
- `phase_r4_uart_mqtt.jsonl`
- `phase_r4_diag_epochs.json`、`phase_r4_serial_events.txt`
- `phase_g_r4_restore.jsonl`、`phase_g_r4_final_state.jsonl`、`phase_g_r4_observation.jsonl`、`phase_restore_verify_r4_stdout.log`
- 各阶段 stdout 摘要、`result_summary.json`、`SHA256SUMS`
'''
(OUT/'README.md').write_text(readme,encoding='utf-8')
# SHA
lines=[]
for p in sorted(OUT.iterdir()):
    if p.name=='SHA256SUMS' or not p.is_file(): continue
    lines.append(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}')
(OUT/'SHA256SUMS').write_text('\n'.join(lines)+'\n')
print('FINALIZED_R4 obs',json.dumps(obs,ensure_ascii=False))
