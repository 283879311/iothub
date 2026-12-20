# DP-05 第四轮 DP-06A 真机复验脚本（2026-12-20）

本目录为第四轮 DP-06A 真机验收使用的脚本原样留存，供审计与复跑参考；不含凭据、设备 MAC、局域网地址或 token。

## 说明

- 执行目录为本地临时目录 `/tmp/dp06a-r4`；`r3lib.py` 通过 `sys.path` 引用 `tools/dp05_acceptance/dp05lib.py`，证据路径为 `/tmp/dp06a-r4/evidence`，凭据全部由环境变量注入。
- 本轮 `dp05lib.py` 在原版本上增加向后兼容的 `data_log` / `subscription_generation` 通知明细记录，并已同步到 `tools/dp05_acceptance/dp05lib.py`，满足“通知回调独立保存明细，在 wait_data()/take_data() 清空列表前记录”的判据。
- 目标：`IotHub-C8E4`，候选镜像 `1.3-ae607a1f-dirty` / `build_sha a86e6ce8f`；自定义 MQTT `139.9.93.245:1883`、ThingsBoard `139.9.93.245:21883`；UART1 `/dev/ttyUSB1`、console `/dev/ttyUSB0`。
- 主要脚本：
  - `r4_00_switch_custom.py`：自定义 MQTT 预检/切换。
  - `r4_01_ble_long.py`：F01 MQTT→BLE / UART→BLE 4096 B 各 30 轮，记录 MTU、连接/订阅代次、逐通知时间/长度/摘要、首差与收尾字节。
  - `r4_01b_ble_bidir.py`、`r4_01c_ble_b2u.py`：BLE→MQTT / BLE→UART 4096 B 10 轮；`r4_01b` 保留首次错误路由位图尝试。
  - `r4_02_f05_f06.py`、`r4_02b_f06_unsub.py`、`debug_f06_unsub.py`：F05 积压切路由与 F06 断链/取消恢复订阅；`r4_02b` 用串口 off/on 事件确认取消/恢复窗口。
  - `r4_03_e02_mgmt.py`：UART→BLE 8192 B 突发期间/之后管理命令与恢复。
  - `r4_04_uart_mqtt.py`：115200/9600 UART↔MQTT 4096 B 双向各 10 轮及改参恢复。
  - `r4_06_e1a.py`、`r4_06_e1b.py`：E01A/E01B 各 100 轮三路并发。
  - `final_verify_r4.py`、`build_r4_bundle.py`、`finalize_r4.py`：最终恢复核验与脱敏证据生成。
- 原始证据与摘要见 `evidence/dp05-device-acceptance` 分支 `round4/`；项目文档/生产代码由 codex 维护，本目录不含生产源码修改。
