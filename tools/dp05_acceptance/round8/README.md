# DP-07A R2 真机验收脚本（2026-12-20）

本目录为 DP-07A R2 真机验收脚本留存，供审计与复跑参考；不含凭据、设备 MAC、局域网地址或 token。

- 执行临时目录：`/tmp/dp07a-r2-20261220`；证据目录 `/tmp/dp07a-r2-20261220/evidence`；基线临时文件 `/tmp/dp07a-r2-20261220/state/baseline.json`（本地生成，不入库）。凭据与测试环境参数通过环境变量注入。
- `serial_logger.py`、`reset_capture.py`：串口持续采集与启动日志采集。
- `dp07a_baseline.py`、`dp07a_postflash.py`、`dp07a_finalize.py`：基线、烧录后配置核验、最终 TB 恢复与独立状态核验。
- `r2_priority_u2b.py`：优先项 UART1→BLE 4096B，3 组各 10 轮、组间重连/重订阅，记录 MTU/连接参数/逐通知长度时间及诊断快照。
- `e1_f05_f06.py`：F05 UART/BLE 路由切换积压、F06 断链与取消/重订阅回归（各 3 轮）。
- `e2_cr01.py`：CR-01：MQTT→BLE+UART1 扇出下立即取消/前缀后取消/断链重连，验证旧 BLE 0 B 与 UART1 4096 B 完整。
- `e3b_cr02.py`：CR-02 突发切换、快速切回，以及 paced 10×4096B UART1→BLE / UART1→MQTT 与队列快照。
- `e3c_cr02_idle_other.py`：CR-02 空闲切换首条 128 B 与仅改其他来源 728 B 场景。
- `e4_concurrency.py`：E01A/E01B 三通道并发各 50 轮（每轮 3×600B）与管理命令穿插。
- `build_round8_bundle.py`：脱敏证据包生成器与 SHA256SUMS。
- 结果：Host/Contract、构建、优先 UART1→BLE 3×10、CR-01/02、F05/F06、E01A/B、最终恢复均通过。证据与摘要见 `evidence/dp05-device-acceptance` 分支 `round8/`；R1 失败记录在 `round7/`。
