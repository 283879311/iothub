# DP-05 第三轮真机验收证据包（脱敏）

- 日期：2026-12-20 上午
- 设备：`IotHub-C8E4`
- 部署镜像：`1.3-ae607a1f-dirty` / `build_sha 350f3752c` / BIN 1,182,544 B / SHA-256 `5a528622…`
- 源码：`ae607a1ffdff50f2bf6cc646704c36a05be1ec00` + 本地未提交增量补丁 `DP-05AB-ae607a1f.patch`（未提交/未推送源码；原工作区未改；`main` 未动）
- 说明：第一、二轮失败与历史记录保留在证据分支根目录与 `round2/`；本目录为第三轮追加脱敏证据，不含凭据/token/设备 MAC/SSID/STA IP/网关/NVS。原始串口日志含设备地址与局域网信息，仅本地留存；本包提供脱敏启动摘要、周期 `pipe` 快照、阶段事件与 PUBACK 摘录。

## 结果摘要

| 阶段 | 结果 | 摘要 |
|---|---|---|
| A | **PASS** | `1.3-ae607a1f-dirty/350f3752c` 身份一致，DHCP/GOT_IP、MQTT TB 21883 连接，70 s 无异常复位；原 MQTT/UART/路由/网络配置保持 |
| B/D01/F01 | **PARTIAL/FAIL** | MQTT↔UART 4096 B 在 115200/9600 各 10/10 PASS；D01 600/1024/2048、二进制透明、RPC/数据隔离、自定义 RPC PASS；BLE→MQTT 4096 3/3 PASS；**MQTT→BLE 4096 0/2 FAIL**（3840/4093 B，`notify failed rc=0x6`，D5）；F01 PARTIAL/FAIL；首轮 MQTT→UART 4082 B 保留为 O1 |
| F05/F06 | **PASS** | F05 真实积压 3/3：旧前缀合法、`pipe[0] tx=8704 drop=256`、队内 stale 推断 3328 B、未选 BLE 0、新路由精确；F06 中途断链收到 256 B 前缀、重连 0 旧字节、新 128 B 精确、`pipe[1] tx=3712 drop=512` 合计 4224 B 闭合 |
| 9600 | **PASS** | 9600 8N1 改参重启与恢复 115200 8N1；双向 4096 B 各 10/10，逐字节一致、收尾无多余 |
| E01 | **PASS** | E01A/E01B 各 100 轮（合计 200 轮），每轮三源×600 B，零缺失/零多余；每环 MQTT 上行 60,000 B（300 条，DUP=0，mid 唯一），`dp_enq_bytes` 增量 60,000 B 与目标一致；20 次管理命令/环全成功 |
| E02 | **PASS（最终轮）** | 四子项加压恢复标记全部精确、无旧字节、无重启、管理命令可用；pipe 快照记录 overrun/drop；尝试 2 的 UART→BLE 8 KB 突发 BLE `msys out of mbufs` / GATT `Insufficient Resource` 保留为 D5 |
| G | **PASS** | 原 MQTT `tb_selfhost:21883`/原 token、UART 115200 8N1、路由 2/5/2、loopback=false、网络选中字段恢复并核验；TB 测试共享属性清理；10 分钟观察见下 |

10-minute observation summary: {"event": "observation_summary", "duration_s": 600, "tb_polls": 40, "tb_all_200": true, "tb_latest_first_ms": 1797729570903, "tb_latest_last_ms": 1797730152043, "tb_ts_monotonic": true, "tb_max_gap_ms": 20558, "tb_continuous_ok": true, "ble_samples": 10, "ble_all_ok": true, "ble_uptime_monotonic": true, "reset_reasons": ["software"], "mqtt_connected_all": true, "network_connected_all": true, "ok": true, "ts": "2026-12-20T09:29:36+0800"}

## 缺陷与观察项

- **D1（第二轮）**：UART TX 大消息丢块——第三轮 UART 侧复验通过（4096 B 115200 复测 10/10、9600 10/10、F05/F06 统计）；保留 O1。
- **D2（第二轮）**：MQTT 聚合重叠丢块——第三轮复验通过（UART→MQTT 4096 B 115200/9600 各 10/10；E01A/B 各 100 轮，`dp_enq_bytes` 与目标各 60,000 B 一致）。
- **D3（第二轮）**：BLE ~40 s 连接参数更新超时——本轮未重测（脚本仍约每 18 s 重连规避），待 DP-06。
- **D4（第二轮）**：TB v1 RPC 配置与 demo DNS 本轮未重测，维持 `NOT_COVERED`。
- **D5（第三轮新增，P1）**：BLE 通知资源不足导致短写/丢字节及管理命令间歇失败。MQTT→BLE 4096 B 复验 2/2 失败（3840/4093 B，`bt_gatts: notify failed: rc=0x6`，`pipe[1]` drop 256/3 B）；UART→BLE 8192 B 突发曾出现 `msys out of mbufs (len=30)` 及 BLE GATT `Insufficient Resource`（管理命令一次失败，最终轮通过）。建议并入 DP-06/独立修复并重跑 F01 MQTT→BLE、F06、E02。
- **O1（第三轮观察）**：115200 MQTT→UART 首轮实收 4082/4096 B、首差 0，设备同窗口 `pipe[0] tx=4096 drop=0`；原始流诊断 1 次落盘（`phase_r3_m2u_stream_debug.json`）与连续读重测 10/10 未复现，主机串口/观测链路原因待查。
- **测试脚本注记**：`phase_r3_4096_115200_retest.jsonl` 的 U2M 分支 round0 记录 0 B（设备 `pipe[0].rx` 未增加，主机串口写/读线程并发异常）；U2M 10/10 以 `phase_r3_4096_115200.jsonl` 连续测试为准。

## 文件

- `firmware_r3_manifest.json`、`port_probe.txt`、`phase_a_r3_pre_config.json`、`phase_a_r3_boot_ok.txt`、`phase_a_r3_status_a03.jsonl`
- `phase_r3_switch_custom.jsonl`、`phase_r3_m2u_stream_debug.json`、`phase_r3_4096_115200.jsonl`、`phase_r3_4096_115200_retest.jsonl`、`phase_r3_m2b_check.jsonl`、`phase_r3_d01.jsonl`、`phase_r3_9600.jsonl`
- `phase_r3_f05_attempt_no_backlog.jsonl`、`phase_r3_f05.jsonl`、`phase_r3_f06.jsonl`
- `phase_r3_e1a.jsonl`、`phase_r3_e1b.jsonl`、`phase_r3_e1_aborted_partial_e01a100_e01b25.jsonl`、`phase_r3_e1_dp_enq_recheck.json`、`phase_r3_puback_epoch2.jsonl`
- `phase_r3_e2.jsonl`、`phase_r3_e2_attempts_notes.md`、`phase_r3_e2_attempt1_harness_accounting.jsonl`、`phase_r3_e2_attempt2_partial_gatt_error.jsonl`、`phase_r3_e2_attempt3_partial_harness_error.jsonl`、`phase_r3_e2_attempt3_stdout.log`、`phase_r3_e2_final_stdout.log`
- `phase_r3_pipe_snapshots.json`、`phase_r3_serial_events.txt`
- `phase_g_r3_restore.jsonl`、`phase_g_r3_restore_stdout.log`、`phase_g_r3_final_state.jsonl`、`phase_g_r3_observation.jsonl`
- `result_summary.json`、`SHA256SUMS`
