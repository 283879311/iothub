# DP-07B 真机验收证据包（脱敏）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`
- 部署镜像：`1.3-c0c212ba-dirty` / `build_sha 9a7f2504c` / BIN 1,184,336 B / SHA-256 `dc9d6f12…`
- 源码：干净 `c0c212ba9c62131ef9e0b5809cd3f24324649830` + `DP-07B-on-c0c212ba.patch`；原工作区/PR #13/生产源码/文档未改
- 说明：本目录为 DP-07B 脱敏证据；不含凭据、token、设备 MAC、SSID、STA IP、网关、NVS 或固件镜像。

## 结论：**PASS**

| 项目 | 结果 | 摘要 |
|---|---|---|
| Host/Contract | **PASS** | required/extra 全部 RC=0；出现 `PASS DP-07B SDK stall, local bidirectional progress and session change` 与 `PASS DP-07B 300/1200/2400 baud 4096 B, 8E2 deadline and 115200 restore` |
| 构建/资源 | **PASS** | BIN 1,184,336 B；较 R2 +336 B；Flash Code +324 B、Flash Data +16 B、DRAM +264 B、IRAM 0、无新增任务；发送任务 2560 B 栈未变 |
| **CR-03** | **PASS（Host 精确 stall + 真机压力覆盖）** | Host 独立 pthread 冻结 SDK 入队，放行前本地双向路径完成；真机 6/1/0 路由、MQTT 3328 B 上行压力下 2/2 轮 BLE→UART1 128 B 与 UART1→BLE 256 B 均先于 MQTT 完成，流逐字节一致。首轮 8192 B 超入口容量丢弃 2552 B 记录为超载观察 |
| **CR-04 低速串口** | **PASS** | 300/1200/2400/115200 8N1 MQTT→UART1 4096 B 全精确；耗时 137.229/35.199/17.813/1.015 s；每档 UART1 `tx=4096 drop=0 busy_timeout=0`；恢复 115200 |
| R2 优先项 | **PASS** | UART1→BLE 3 组×10 轮 30/30；`rx=122880 tx=122880 overrun=0 drop=0 busy_timeout=0`；MTU 256、45ms/0/420ms、32 通知(253+3 B) |
| CR-01/CR-02 | **PASS** | 取消/断链扇出 3/3；空闲首条128B、仅改其他来源728B、突发切换、快速切回均通过；paced UART1→BLE/MQTT 4096B 各 10/10；窗口 `rx=81920`、overrun/drop/busy_timeout=0 |
| F05/F06 | **PASS** | UART/BLE 切换各 3/3；断链与取消/重订阅各 3/3 |
| E01A/B | **PASS** | 各 50 轮、各 90,000 B 零失败；管理命令各 10/10（最大 771.4/756.1 ms） |
| ThingsBoard | **PASS** | 恢复 TB 后 `device.info`/`config.get`/`uart.runtime` 平台包装 HTTP 200、内部 id 原样、topic 后缀 26/27/28；实时 shared attr data 96 B 精确转发，清理后空 |
| 最终恢复 | **PASS** | TB `tb_selfhost:21883`、UART 115200 8N1、路由 2/5/2、网络一致、共享属性空、无重启、telemetry 1.3 s、`overall_ok=true` |

## 说明与限制
- 无法在授权环境确定性冻结真实 SDK 内部锁；Host 故障注入覆盖精确 stall/断线/失效通知/异步失败/重复扇出；真机覆盖 MQTT 上行压力下本地双向转发。
- 首轮 CR-03 8192 B 连续压力超过入口 4 KiB 容量触发 `queue full` 10 次/2552 B（符合持续过载可能丢弃说明）；改用 3072 B 压力后 2/2 通过；原始记录保留。
- F05 BLE 切换首跑 2/3 收到切换前设备已发送通知的 BlueZ 延迟投递；串口确认切换后无设备通知；增加主机静默排空后 3/3 通过；原始记录保留。
- 串口：Guru/WDT/panic/notify failed/msys out/rate limited 均 0；4 次 `tcp_read`/`MQTT_EVENT_ERROR` 为低速改参计划重启断链；末次启动 `dp_enq_bytes=124528 dp_fail_bytes=0`；diag stack-watch 不含 `mqtt_dp_flush`，仅记录 `mqtt_task` 最小余量 772 B，无栈溢出。
- 启动存在既有 core dump 分区内容 26,272 B（未清空分区）。

## 文件
`firmware_r9_manifest.json`、`port_probe.txt`、`phase_a_flash_write.txt`、`phase_a_boot_ok.txt`、`phase_a_pre_config.jsonl`、`phase_a_post_flash.jsonl`、`phase_0_host_required.log`、`phase_0_host_extra.log`、`phase_0_build_summary.txt`、`phase_0_size_new.log`、`phase_0_size_prev_dp07a_r2.log`、`phase_b_priority_u2b.jsonl`、`phase_c_low_baud.jsonl`、`phase_d_cr03_attempt1_overload.jsonl`、`phase_d_cr03_local.jsonl`、`phase_e_f05_f06_attempt1_host_queue.jsonl`、`phase_e_f05_f06.jsonl`、`phase_e_cr01.jsonl`、`phase_e_cr02.jsonl`、`phase_e_cr02_idle_other.jsonl`、`phase_e_e01_concurrency.jsonl`、`phase_f_tb_regression.jsonl`、`phase_f_final_state.jsonl`、`phase_serial_events.txt`、`phase_serial_summary.json`、`result_summary.json`、`SHA256SUMS`。
