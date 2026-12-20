# DP-07C 第 7 节双目标对照诊断证据（脱敏）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`；复用镜像 `1.3-c0c212ba-dirty` / `9a7f2504c`（未重建、未重烧、未改 UART 参数、未写共享属性）
- 路由：临时 `6/0/0`（UART1→BLE+MQTT），原自定义 MQTT 后端，UART1 115200 8N1；同一 BLE 连接/订阅，MTU 256，策略 45ms/0/420ms；SUBACK `[1]`；上行主题无历史保留消息（0 条）。
- 脚本来源：提交 `c726eccd` 独立副本；诊断记录单独存于 `round10_dual/`，未覆盖 `round10/` 或 `round10_diag/`。

## 结论：**BOTH_OK（双目标对照通过，原问题仍未复现）**

| 项目 | 结果 | 摘要 |
|---|---|---|
| 3 对（6 轮）原始载荷 | **PASS** | R0/R1 摘要固定；BLE 4096 B、MQTT 4096 B 均与发送逐字节一致；三组对比差异区间为空、`first_diff=None`、尾部 0 B；第一对单列于 `phase_dual_rounds.jsonl` |
| 原始字节 | **PASS** | 每轮保存 UART 发送帧、BLE 原始通知逐段、BLE got/tail/拼接、MQTT 原始回调消息逐段、MQTT got/tail/拼接；偏移 360 逐字节一致；BLE 回调拼接==got |
| 计数 | **PASS** | 起止同启动段差值：UART1 rx +24576、BLE tx +24576、MQTT tx +24576、主机 BLE/MQTT 各 +24576 B；overrun/drop/busy_timeout 增量均 0；`dp_enq_bytes +24576`、`dp_fail_bytes +0`；`ble_tx deferred +40 partial +3 resumed +40` |
| 串口 | **PASS** | 无 `queue full`/`notify failed`/`msys out of mbufs`/Guru/WDT/panic/限频/tcp错误；192 条 DATA 通知时间已归档 |
| 恢复 | **PASS** | TB `tb_selfhost:21883` 在线、UART1 115200 8N1 saved/active、路由 2/5/2、网络基线一致、共享属性空、无重启、TB telemetry 0.3 s、`overall_ok=true` |

## 分流与限制
- 结果对应“**两端均正常**”：本次双目标对照通过，但 6/0/0 新增 MQTT 目标会改变调度和占用，**不能据此认定原单目标故障已经修复**；第十轮 UART1→BLE 首失败（`first_diff=360`）仍未复现。
- 无独立线上 GPIO/HCI 被动采线观测；`ser.write` 返回值不作为线上字节证明。
- 未自动执行 Stage B–F；建议下一轮保留原始取样，按原 `2/0/0` 从 Stage A 开始完整回归并单列原失败。

## 文件
`diagnosis_manifest.json`、`port_probe.txt`、`phase_0_pre_config.jsonl`、`phase_0_baseline.jsonl`、`phase_dual_control.jsonl`、`phase_dual_rounds.jsonl`、`phase_dual_stdout.log`、`phase_serial_events.txt`、`phase_serial_data_notify_times.json`、`phase_serial_summary.json`、`phase_final_state.jsonl`、`raw/`（6 轮原始帧与逐通知/消息记录）、`result_summary.json`、`SHA256SUMS`。
