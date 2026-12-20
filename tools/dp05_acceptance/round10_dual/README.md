# DP-07C 第 7 节双目标对照诊断脚本（2026-12-20）

本目录为第 7 节双目标对照诊断独立脚本副本，基于第 6 节脚本提交 `c726eccd`；不含凭据、设备 MAC、局域网地址或 token。

- 执行临时目录：`/tmp/dp07c-dual-20261220`；基线临时文件 `state/baseline.json`（本地生成，不入库）。镜像保持 `1.3-c0c212ba-dirty / 9a7f2504c`，未重建、未重烧、未改 UART 参数、未写共享属性。
- `dual_round10.py`：临时自定义 MQTT 后端、路由 `6/0/0`、UART1 115200 8N1、同一 BLE 连接/订阅；最多 3 对原始 R0/R1 载荷，每轮一次 4096 B UART 写入；同步保存 UART 发送、BLE 逐通知原始字节/got/尾部/拼接、MQTT 原始回调消息/got/尾部/拼接；逐轮输出 sent↔BLE、sent↔MQTT、BLE↔MQTT 差异（含首末偏移、完整区间、两侧实际字节、首差附近 16 B、偏移 360）；采集同启动段 pipe/ble_tx/dp_enq_bytes/dp_fail_bytes。
- `dp07a_baseline.py`、`round10_baseline.py`：只读基线。
- `round10_restore_verify.py`：恢复路由 2/5/2 与 TB 原连接后独立核验。
- `build_round10_dual_bundle.py`：脱敏证据包与递归 `SHA256SUMS`。
- `serial_logger.py`、`reset_capture.py`、`r3lib.py`、`r3_serial.py`：串口采集与辅助库。
- 结果：3 对（6 轮）BLE 与 MQTT 均逐字节正确，`overrun/drop/busy_timeout` 增量 0，UART1 rx/BLE tx/MQTT tx/两个主机接收端各 +24576 B，`dp_enq_bytes +24576`、`dp_fail_bytes +0`；原问题未复现，B–F 未执行。证据见 `evidence/dp05-device-acceptance` 分支 `round10_dual/`。
