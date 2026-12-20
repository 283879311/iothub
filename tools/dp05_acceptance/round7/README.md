# DP-07A 真机验收脚本（2026-12-20）

本目录为 DP-07A 真机验收脚本留存，供审计与复跑参考；不含凭据、设备 MAC、局域网地址或 token。

- 执行临时目录：`/tmp/dp07a-20261220`；证据目录 `/tmp/dp07a-20261220/evidence`；基线临时文件 `/tmp/dp07a-20261220/state/baseline.json`（本地生成，不入库）。凭据与测试环境参数通过环境变量注入。
- 依赖：`tools/dp05_acceptance/dp05lib.py`、`r3lib.py`（MQTT/BLE/UART 辅助）、`bleak`、`paho-mqtt`、`pyserial`、Linux + BlueZ。
- `serial_logger.py`、`reset_capture.py`：串口持续采集与启动日志采集。
- `dp07a_baseline.py`：烧录前设备/TB 配置基线快照（本地文件与脱敏事件）。
- `dp07a_postflash.py`：烧录后身份、配置保持、MQTT/UART 运行时核验。
- `e1_f05_f06.py`：F05 UART/BLE 路由切换积压、F06 断链与取消/重订阅回归（各 3 轮）。
- `e2_cr01.py`：CR-01：MQTT→BLE+UART1 扇出下，立即取消订阅/前缀后取消订阅/断链重连，验证旧 BLE 字节为 0 与 UART1 4096B 完整。
- `e3_cr02.py`：CR-02 初版（保留首轮脚本失败与连续 40KB 突发观察）：空闲首条 128B、突发切换、快速切回、仅改其他来源、连续 40KB 吞吐观察。
- `e3b_cr02.py`：CR-02 修正版：遵守 BLE 200ms 限频与 MQTT 聚合排空后重测突发/快速切回；paced 10×4096B UART1→BLE 与 UART1→MQTT 吞吐/队列峰值测量。
- `dp07a_finalize.py`：恢复 TB 后端、路由 2/5/2、核验 UART/网络/共享属性/TB telemetry 与最终状态。
- `build_round7_bundle.py`：脱敏证据包生成器与 SHA256SUMS。
- 结果：Host/Contract、构建、F05/F06、CR-01、CR-02 多数项通过；**UART1→BLE paced 4096B 第 0 轮失败（3856/4096，输入队列满丢 240B）**，按首失败即停未执行 E01 并发。原始证据与摘要见 `evidence/dp05-device-acceptance` 分支 `round7/`。
