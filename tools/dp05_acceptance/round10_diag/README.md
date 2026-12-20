# DP-07C 第 6 节 UART1→BLE 定点诊断脚本（2026-12-20）

本目录为第 6 节定点诊断脚本独立副本，基于第十轮脚本提交 `972b82f6`；不含凭据、设备 MAC、局域网地址或 token。

- 执行临时目录：`/tmp/dp07c-diag-20261220`；基线临时文件 `state/baseline.json`（本地生成，不入库）。镜像保持 `1.3-c0c212ba-dirty / 9a7f2504c`，未重建/未重烧/未改 UART 参数。
- `diag_round10.py`：严格复现 `R10|A|u2b|R0|` / `R10|A|u2b|R1|`（seed `r10a-u2b-0/1`、摘要固定校验）最多 5 对；原测试后端、115200 8N1、路由 2/0/0、同一 BLE 连接/订阅；记录 `ser.write` 返回/时间、BLE 原始通知分段/单调时间/订阅代次/序号、got、尾部、拼接帧及全部差异分析；保存每轮原始字节到 `raw/`。
- `dp07a_baseline.py`、`round10_baseline.py`：诊断前只读基线。
- `round10_restore_verify.py`：恢复路由 2/5/2 与 TB 原连接后独立核验。
- `build_round10_diag_bundle.py`：脱敏证据包与递归 `SHA256SUMS`。
- `serial_logger.py`、`reset_capture.py`、`r3lib.py`、`r3_serial.py`：串口采集与辅助库。
- 结果：5 对（10 轮）全部逐字节一致，未复现第十轮异常；根因仍未确定，DP-07C 仍 FAIL/TEST_PENDING，B–F 未执行。证据见 `evidence/dp05-device-acceptance` 分支 `round10_diag/`。
