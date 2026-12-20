# DP-07C 第 6 节 UART1→BLE 定点诊断证据（脱敏）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`
- 复用镜像：`1.3-c0c212ba-dirty` / `build_sha 9a7f2504c`（未重建、未重烧、未改 UART 参数）
- 脚本来源：第十轮脚本提交 `972b82f6` 独立副本；本轮诊断单独存于 `round10_diag/`，不覆盖 `round10/`。

## 结论：**未复现（NO_REPRODUCTION）**

- 严格复用第十轮 UART1→BLE 两轮载荷与顺序（R0/R1 摘要分别为 `7679dcea…`、`cb6a7471…`），原测试后端、115200 8N1、路由 2/0/0、同一 BLE 连接与 DATA 订阅；最多 5 对。
- **5 对（10 轮）全部逐字节一致**：每轮 4096 B，发送/接收摘要相同，`first_diff=None`、差异区间为空、尾部 0 B、通知 32 条、写入返回 4096；第一对单列于 `phase_diag_rounds.jsonl`（pair=0）。
- 每轮已保存原始发送帧、got、尾部、通知逐段原始字节（`raw/pairXX_rY/notifications.jsonl` 及各 `.bin`），以及全部差异分析结果。
- 第十轮首失败（UART1→BLE R1，`first_diff=360`，期望字节 `0x8E`，第 3 条通知片内偏移 104）仍未解释；原始失败接收字节当时未保存，本次未复现，根因仍未确定。
- 同启动段串口：pipe[0] rx +40960、pipe[1] tx +40960，`overrun`/BLE `drop`/`busy_timeout` 增量均为 0；`ble_tx deferred/resumed` 各 +65、partial +0；320 条 DATA 通知；无 queue full/notify failed/Guru/WDT/panic。
- 无独立 GPIO/HCI 采线观测；`ser.write` 返回值不作为线上字节证明。
- 未执行 Stage B–F；已恢复并独立核验基线：TB `tb_selfhost:21883`、UART1 115200 8N1、路由 2/5/2、网络字段一致、共享属性空、无重启、telemetry 3.2 s、`overall_ok=true`。

## 文件
`diagnosis_manifest.json`、`port_probe.txt`、`phase_0_pre_config.jsonl`、`phase_0_baseline.jsonl`、`phase_diag_control.jsonl`、`phase_diag_rounds.jsonl`、`phase_diag_stdout.log`、`phase_serial_diag_events.txt`、`phase_serial_data_notify_times.json`、`phase_serial_summary.json`、`phase_final_state.jsonl`、`raw/`（10 轮逐段原始字节及分析）、`result_summary.json`、`SHA256SUMS`。
