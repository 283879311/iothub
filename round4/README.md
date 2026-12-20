# DP-05 第四轮 DP-06A 真机验收证据包（脱敏）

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

10-minute observation summary: {"event": "observation_summary", "duration_s": 600, "tb_polls": 40, "tb_all_200": true, "tb_latest_first_ms": 1797733307819, "tb_latest_last_ms": 1797733897868, "tb_ts_monotonic": true, "tb_max_gap_ms": 19990, "tb_continuous_ok": true, "ble_samples": 10, "ble_all_ok": true, "ble_uptime_monotonic": true, "reset_reasons": ["software"], "mqtt_connected_all": true, "network_connected_all": true, "ok": true, "ts": "2026-12-20T10:31:56+0800"}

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
