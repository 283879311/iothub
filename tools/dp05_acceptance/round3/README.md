# DP-05 第三轮真机复验脚本（2026-12-20）

本目录为第三轮 DP-05A/DP-05B 真机验收使用的本地脚本原样留存，供审计与复跑参考；不含凭据、设备 MAC、局域网地址或 token。

## 运行前提

- 本轮脚本在本地临时目录 `/tmp/dp05-r3` 执行：`r3lib.py` 通过 `sys.path` 引用 `tools/dp05_acceptance/dp05lib.py`，证据与日志路径固定为 `/tmp/dp05-r3/evidence`，凭据全部来自环境变量（`IOTHUB_*`、`DP05_EVIDENCE_DIR` 等，不落盘）。
- 目标：设备 `IotHub-C8E4`，候选镜像 `1.3-ae607a1f-dirty` / `build_sha 350f3752c`；自定义 MQTT `139.9.93.245:1883`、ThingsBoard `139.9.93.245:21883`；UART1 `/dev/ttyUSB1`、console `/dev/ttyUSB0`。
- 脚本按本轮实际执行顺序包含：
  - `r3_01_switch_custom.py`：预检并切换自定义 MQTT。
  - `r3_02_4096.py`、`r3_02b_uart_mqtt.py`、`r3_m2b_check.py`：115200 UART↔MQTT / MQTT↔BLE 4096 B 与 BLE 资源不足定位。
  - `r3_03_d01.py`：D01 辅助载荷、二进制透明与 RPC/数据隔离。
  - `r3_04_f05.py`、`r3_04b_f05.py`、`r3_04c_f06.py`：F05/F06 积压队列与断链统计。
  - `r3_05_9600.py`：9600 8N1 改参/重启/双向 4096 B/恢复 115200。
  - `r3_06_e1.py`、`r3_06_e1b.py`：E01A/E01B 各 100 轮三路并发（合计 200 轮，超过计划合计 100 轮下限）。
  - `r3_07_e2.py`：E02 单路/合并加压、管理命令与恢复。
- 不包含凭据文件 `env.sh`；执行时由本地环境提供环境变量。原始证据/报告见 `evidence/dp05-device-acceptance` 分支 `round3/` 与 `docs/dp05-device-acceptance` 报告 §13。
