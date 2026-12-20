# DP-07 ThingsBoard 双向 RPC 真机验收脚本（2026-12-20）

本目录为 DP-07 真机验收脚本留存，供审计与复跑参考；不含凭据、设备 MAC、局域网地址或 token。

- 执行临时目录：`/tmp/dp07-r6`；证据目录 `/tmp/dp07-r6/evidence`；基线临时文件 `/tmp/dp07-r6/state/baseline.json`（本地生成，不入库）。凭据与测试环境参数通过环境变量注入。
- 依赖：`tools/dp05_acceptance/dp05lib.py`（通知明细 `data_log`）、`r3lib.py`（MQTT/BLE/UART 辅助）、`bleak`、`paho-mqtt`、`pyserial`、Linux + BlueZ。
- `serial_logger.py`：串口控制台持续采集。
- `dp07_baseline.py`：只读基准：设备/TB 实例/UUID/凭据一致性、BLE 配置与 UART 运行时快照、TB twoway `device.info`/`config.get`/`uart.runtime` 及串口响应主题校验。
- `dp07_routes.py`：TB wrapper 修改路由至 `2/1/2`、即时回读、UART1→BLE / BLE→UART1 / MQTT→BLE 字节校验、恢复 `2/5/2`、共享属性清理。
- `dp07_uart.py`：TB wrapper 改 UART 至 19200 8N1、核对响应字段与回复先于重启、重连 saved/active 与双向 128B、重复配置 `effect=none`、恢复 115200 8N1 并核验。
- `dp07_custom.py`：切换自定义 MQTT，验证原生 `iothub/rpc`、包装请求拒绝、BLE v1、六方向 4096B 数据回归、恢复路由。
- `dp07_concurrency.py`：适配自 `phase_e1_concurrency.py`，E01A/E01B 各 50 轮三通道并发回归，期望 build_sha `7c370682c`。
- `dp07_tb_restore.py`：自定义期间写入历史 shared attr，恢复 TB 后端，验证历史快照不转发、实时属性转发、清理共享属性、恢复后 TB wrapper 回读、记录平台 raw v1 HTTP 500 限制。
- `dp07_ble_stability.py`：当前镜像单物理 BLE 连接 600s 稳定性回归（60s 静默、64B/s 连续流无 GATT 命令、4096B 样本与管理命令并发、计划断开、独立 post-session 复核）。
- `dp07_final_verify.py`：独立最终状态核验（身份/构建、TB 连接与配置、UART saved/active、路由、网络基线、共享属性为空、TB telemetry 新鲜度）。
- `build_round6_bundle.py`：脱敏证据包生成器（JSONL 键值脱敏、文本 MAC/IP/敏感字面值清洗、SHA256SUMS）。
- 原始证据与摘要见 `evidence/dp05-device-acceptance` 分支 `round6/`。限制说明：TB REST twoway 不支持原始 v1 顶层请求（平台 HTTP 500），原生 TB MQTT v1 由 Host 注入覆盖；当前镜像 BLE 单连接稳定性为 600s，第五轮 15930a89a 的 1800s 长稳记录单独保留。
