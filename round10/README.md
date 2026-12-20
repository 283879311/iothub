# DP-07C 第十轮整合回归证据包（脱敏，首失败失败）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`
- 复用镜像：`1.3-c0c212ba-dirty` / `build_sha 9a7f2504c`（按任务书未重建、未重烧；源整合 HEAD `0ca91282`，产品源码 `da134461`）
- 说明：本目录为 DP-07C 脱敏证据；不含凭据、token、设备 MAC、SSID、STA IP、网关、NVS 或固件镜像。

## 结论：**FAIL / TEST_PENDING（首失败即停）**

| 阶段 | 结果 | 摘要 |
|---|---|---|
| 准备/基线 | **PASS** | 镜像/身份、路由 2/5/2、UART 115200 8N1、TB 21883 在线、共享属性空、网络与串口采集就绪 |
| **A 六向 4096 B** | **FAIL** | UART1→BLE 第 0 轮通过；**第 1 轮收到 4096 B 但 first_diff=360、发送/接收 SHA-256 不同**；32 条通知(253/3)长度和 4096 B 正常，未选出口 0 B；无 queue full/notify failed/错误/重启 |
| B CR-03 时序补证 | **NOT_RUN** | 首失败即停未执行 |
| C F05/F06/CR-01 | **NOT_RUN** | 首失败即停未执行 |
| D E01A/B | **NOT_RUN** | 首失败即停未执行 |
| E TB 远程改参 | **NOT_RUN** | 首失败即停未执行 |
| F 600 s 观察 | **NOT_RUN**（最终恢复 PASS） | 已恢复 TB/UART/路由/网络并核验 `overall_ok=true`，未执行 600 s 观察 |

## 首失败
- 阶段 A `phase_a_sixdir.jsonl`：`u2b` UART1→BLE round 1
- 发送 4096 B，接收 4096 B；`first_diff=360`；发送 SHA-256 `cb6a7471…`，接收 `5e654c9d…`；32 条通知长度交替 253/3、合计 4096 B；`extra_ble/extra_uart/extra_up=0`；到达 1.441 s；无设备异常日志。
- 按任务书保留该首失败并停止新增用例，后续 B–F 全部 NOT_RUN。

## 恢复
- TB `tb_selfhost:21883` 在线，UART1 115200 8N1 saved/active，路由 2/5/2，网络字段与基线一致，共享属性空，无重启，TB telemetry 1.3 s。

## 文件
`firmware_r10_manifest.json`、`port_probe.txt`、`phase_0_baseline_round10.jsonl`、`phase_0_pre_flash_state.jsonl`、`phase_a_sixdir.jsonl`、`phase_f_final_state.jsonl`、`phase_serial_events.txt`、`phase_serial_summary.json`、`result_summary.json`、`SHA256SUMS`。
