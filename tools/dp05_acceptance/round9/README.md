# DP-07B 真机验收脚本（2026-12-20）

本目录为 DP-07B 真机验收脚本留存，供审计与复跑参考；不含凭据、设备 MAC、局域网地址或 token。

- 执行临时目录：`/tmp/dp07b-20261220`；证据目录 `/tmp/dp07b-20261220/evidence`；基线临时文件 `/tmp/dp07b-20261220/state/baseline.json`（本地生成，不入库）。凭据与环境参数通过环境变量注入。
- `dp07a_lib.py`、`r3lib.py`、`serial_logger.py`、`reset_capture.py`：BLE/MQTT/UART 采集与辅助库（`dp07a_lib` 内已按本轮期望镜像 `9a7f2504c` / `1.3-c0c212ba-dirty` 配置）。
- `dp07a_baseline.py`、`dp07a_postflash.py`：烧录前基线与烧录后配置保持核验。
- `r2_priority_u2b.py`：DP-07A R2 优先项 UART1→BLE 4096 B，3 组各 10 轮、组间重连/重订阅，记录 MTU/连接参数/逐通知长度时间及启动段诊断差值。
- `low_baud_uart.py`：CR-04 300/1200/2400/115200 8N1 下 MQTT→UART1 4096 B 逐字节、改参重启、saved/active、UART1 pipe 统计与最终恢复 115200。
- `cr03_local.py`：CR-03 真机近似覆盖：路由 6/1/0、MQTT 上行压力下验证 BLE→UART1 与 UART1→BLE 本地双向转发和 MQTT 流顺序/完整性。真实 SDK 内部锁冻结由 Host `PASS DP-07B SDK stall` 覆盖。
- `e1_f05_f06.py`：F05 UART/BLE 路由切换、F06 断链与取消/重订阅回归（含主机 BLE 队列排空修正）。
- `e2_cr01.py`、`e3b_cr02.py`、`e3c_cr02_idle_other.py`、`e4_concurrency.py`：CR-01/CR-02、paced 4096 B、E01A/B 并发回归。
- `finalize_tb.py`：恢复 TB 配置/路由/UART，执行 ThingsBoard 双向 RPC（device.info/config.get/uart.runtime）、实时 shared attr data 转发及独立最终核验。
- `build_round9_bundle.py`：脱敏证据包生成器与 SHA256SUMS。
- 结果：DP-07B 本轮真机验收通过；证据与摘要见 `evidence/dp05-device-acceptance` 分支 `round9/`。
