# R-03 BLE 实际断链积压验证（脱敏证据）

- 日期：2026-12-21
- 基线：`main@76a55005bd0d7fd30ffc1906ccaed86ae75cc2d8`
- 设备：`IotHub-C8E4`
- 复用镜像：`1.3-24485527-dirty` / `build_sha=741022d8d`（未重烧）
- 结论：**PASS**（正式第 5 次执行；S1 ×3 + S2 ×3 全部通过；设备已恢复）
- 说明：第 1–4 次尝试保留在 `attempts/`：第 1、2 次未建立真实积压（`NOT_COVERED`）；第 3 次已建立积压但回连 CMD 重复交付超时；第 4 次脚本参数错误。第 5 次为正式 3+3 轮。
- 关键现象：控制台首次打开触发一次上电复位，发生于任何配置/测试数据之前；正式测试开始后无重启。各正式轮 `before/after` 使用同启动段诊断快照；真实积压判据为 `pipe[1].tx + pipe[1].drop = 4096`、`drop > 0`、`busy_timeout = 0`，并有设备 `data TX subscribe off` 与 `central disconnected` 时序及主机通知前缀；主机未调用 `stop_notify`。
- 正式轮结果：S1 R1/R2/R3：旧前缀 256/509/509 B，BLE `tx/drop` 2304/1792、2560/1536、2304/1792 B，重连静默 0 B，新 128 B 精确；S2 R1/R2/R3：旧前缀 512/512/509 B，BLE `tx/drop` 同上系列，UART1 旧 4096 B 全部逐字节一致，重连后 BLE 与 UART1 均收到精确 128 B 新标记。全部轮次 `busy_timeout=0`、无硬错误、无重启、无旧续发。
- 证据：`rounds/S1_R1..S2_R3/` 为正式轮；`attempts/attempt1..4/` 为失败/未覆盖尝试；`r03_control.jsonl` 为控制与恢复记录；`serial_final_events.log` 为脱敏串口事件摘录；原始未脱敏串口日志与本地凭据不在本证据包。测试脚本位于独立 `test/dp05-device-acceptance` 分支 `tools/dp05_acceptance/r03_741022d8d/`。
