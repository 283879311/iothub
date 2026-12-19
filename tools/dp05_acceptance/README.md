# DP-05 BLE/UART 本地功能验收脚本

> 状态：CURRENT（2026-12-19 真机验收的脱敏参数化副本）
>
> 范围：BLE CMD 配置、BLE/UART 数据面、UART 参数与重启、回环/独占/路由切换、配置恢复核验。
>
> 不包含 MQTT 测试：2026-12-19 指定 DP-05 镜像（`1.3-bab82b4e-dirty` / `build_sha 93bb8365f`）在 DHCP 启动阶段因缺少 `e9c42d85` 进入 `offline_pending_config`，MQTT 阶段 `BLOCKED`。修复镜像获批并完成 Wi-Fi/MQTT 验证后，再补充自定义 MQTT 与 ThingsBoard 脚本。

## 前置条件

- Linux + Python 3，`bleak`（例如仓库 `.venv-bleak`）；`pyserial`。
- 设备运行目标 DP-05 镜像，BLE 正常广播，可通过 BLE CMD 登录。
- UART1 测试口（默认 `/dev/ttyUSB1`）已接目标 UART1 TX/RX/GND；烧录/调试串口单独使用。
- 不要将凭据写入脚本、日志或提交；仅通过环境变量注入。

## 环境变量

| 变量 | 必需 | 说明 |
|---|---|---|
| `IOTHUB_BLE_ADDR` | 建议 | 设备 BLE 地址（用于直接重连；重启后地址不变时最快）。未设置时走扫描。 |
| `IOTHUB_BLE_USER` | 否 | BLE 管理用户名，默认 `admin`。 |
| `IOTHUB_BLE_PASSWORD` | 是 | BLE 管理口令；缺失时脚本拒绝运行。 |
| `IOTHUB_BLE_NAME_PREFIX` | 否 | 扫描前缀，默认 `IotHubBLE-`。 |
| `IOTHUB_UART_PORT` | 否 | UART1 测试串口，默认 `/dev/ttyUSB1`。 |
| `DP05_EVIDENCE_DIR` | 否 | 输出目录，默认 `./dp05_evidence`。输出 JSONL 含测试载荷哈希/统计，不含凭据。 |
| `DP05_EXPECT_MQTT_BACKEND/HOST/PORT/TLS` | 否 | `phase_g_restore.py` 恢复核验的期望 MQTT 配置（默认 `tb_selfhost` / `139.9.93.245` / `21883` / `0`）；不改设备，仅比对。 |

```bash
export IOTHUB_BLE_ADDR=<BLE address>
export IOTHUB_BLE_USER=admin
read -r -s -p "BLE password: " IOTHUB_BLE_PASSWORD; echo; export IOTHUB_BLE_PASSWORD
export IOTHUB_UART_PORT=/dev/ttyUSB1
export DP05_EVIDENCE_DIR="$PWD/dp05_evidence"
```

## 脚本

| 脚本 | 覆盖 | 说明 |
|---|---|---|
| `dp05lib.py` | 公共库 | BLE CMD/DATA、UART、配置/路由辅助、脱敏、证据写入 |
| `phase_b_local.py` | B01-1/B01-2/B01-7/B01-12、B02 本地尺寸 | 20/256/600 ×10 轮，1024 ×10，2048/4096 ×3；逐字节/哈希比对与未选端 0 字节检查。每块短 BLE 会话后重连，避免主机侧连接参数更新超时。 |
| `phase_c_uart.py` | C01 参数矩阵、C02 异常参数 | 每次改参触发整机重启并重连，核对 `config.get`/`uart.runtime.active` 与双向 64 B 收发；C02 验证错误码、配置不变、不重启及重复提交。 |
| `phase_f_local.py` | F03/F04/F05（本地部分） | 回环断连恢复、MQTT 独占时 BLE `uart.send` 拒绝、动态路由切换观察。F05 的旧积压条件未能可靠建立时按 `PARTIAL/NOT_COVERED` 解读。 |
| `phase_g_restore.py` | 恢复与最终核验 | 恢复 UART 115200 8N1 / 路由 2,5,2 / 关闭回环，核对保存值、运行态、MQTT 与网络选中字段。 |

## 运行顺序（设备授权后）

```bash
python3 tools/dp05_acceptance/phase_b_local.py
python3 tools/dp05_acceptance/phase_c_uart.py
python3 tools/dp05_acceptance/phase_f_local.py
python3 tools/dp05_acceptance/phase_g_restore.py
```

`phase_c_uart.py` 会按任务书多次重启设备、修改 UART 参数并重新连接 BLE；必须确认当前设备身份、授权字段和恢复条件后再执行。任何身份不符、超时或结果不确定时停止并保留证据。

## 注意

- 设备 BLE 连接参数更新在本机曾出现 `status=531` / `reason=0x213` 断连（约 8–15 秒）；脚本采用短会话与直接重连。若更长场景需要保持连接，先排查该交互。
- UART 回环/单向测试曾观察到主机端偶发 0 B/41 B（设备 `tx_sequence` 已递增到 64 B）；干净复跑通过，根因未定位。复跑时保留 `uart.runtime` 计数以便判断。
- 本目录脚本是验收执行脚本的脱敏参数化副本，已做语法检查；改动后请先在非设备路径检查，再按授权执行。
- 真实设备结果与证据见 `docs/dp05-device-acceptance` 报告及 `evidence/dp05-device-acceptance` 证据分支。

## 第二轮追加（2026-12-19 晚，候选镜像 1.3-ae607a1f / build_sha 3eda2ed64）

第二轮在 `fix/dp05-dhcp-dns-20261219 @ ae607a1f` 镜像上执行，新增 MQTT/ThingsBoard 验证脚本。运行前除上文基础变量外，还需按需注入：

| 变量 | 用途 |
|---|---|
| `IOTHUB_STA_MAC` | 设备 STA MAC 的 12 位大写十六进制（用于构造 `iothub/{MAC}/data/{up,down}` 主题；本地环境注入，不入库） |
| `IOTHUB_CUSTOM_HOST/PORT` | 自定义 MQTT broker（默认端口 1883） |
| `IOTHUB_TB_HOST/PORT/UUID` | ThingsBoard broker 与设备 UUID（默认端口 21883） |
| `IOTHUB_TB_TOKEN` | ThingsBoard 设备访问令牌（本地注入；必须使用设备当前真实 token，测试结束恢复） |
| `IOTHUB_TB_API_KEY` / `IOTHUB_TB_BASE` | ThingsBoard REST API 管理员凭据与基础 URL（本地注入） |
| `IOTHUB_DEMO_HOST/PORT/TOKEN` | 可选 ThingsBoard demo DNS 探测 |
| `DP05_OBSERVE_SECONDS` | 在线观察秒数（默认 600） |

新增脚本：

| 脚本 | 覆盖 |
|---|---|
| `r2lib.py` | MQTT paho 客户端封装、ThingsBoard REST 封装、BLE 会话刷新辅助 |
| `phase_b_full.py` | 六向 20/256/600 B ×10、1024/2048/4096 B 扩展、B01-7..12 矩阵、MQTT `iothub/rpc` 改路由 |
| `phase_c_mqtt_uart.py` | MQTT RPC 修改 UART 参数 C01-2/4/6、重启重连、saved/active 与 MQTT↔UART 双向数据 |
| `phase_d1_custom.py` / `phase_d1_custom_part2.py` | 自定义 MQTT 上下行尺寸、二进制透明、RPC/数据隔离、MQTT RPC 改路由 |
| `phase_d2_thingsboard.py` / `f08_reconnect.py` | ThingsBoard 共享属性下行、telemetry 上行、历史属性忽略、重连后实时数据；RPC v1 经 TB REST 包装的边界记录 |
| `phase_e1_concurrency.py` | 两组环形路由三路并发 50 轮/组、1800 B/轮、管理命令穿插 |
| `phase_e2_congestion.py` | BLE/UART/MQTT 短时加压、收发差异、堆、管理延迟、恢复 |
| `phase_f_retests.py` / `phase_f_retry.py` | F01/F02/F05/F07 复验（F02 BLE 隔离、F07 等待聚合 flush） |
| `restore_verify.py` | 恢复原 MQTT/UART/路由/回环并核验（静态网络字段需对照预录快照人工核对） |
| `observe_online.py` | 10 分钟在线观察（BLE 状态采样 + ThingsBoard telemetry 心跳时间戳） |
| `demo_dns_probe.py` | 可选 demo.thingsboard.io DNS/连接探测并恢复原 TB |

注意（第二轮实测，详见证据分支）：

- `MQTT→UART` 4096 B 与 `UART→MQTT` 4096 B 在当前镜像存在数据丢弃/损坏（UART TX ring 反压丢弃 + MQTT 聚合 flush 重叠时 `app_mqtt_dataplane_write` 返回 `off=0`）；脚本按原始结果记录，不做自动重试或掩盖。
- BLE 连接约 40 秒（连接参数更新过程超时，reason `0x222`）断开；脚本使用周期重连（Holder/maybe）；更长会话需先处理该问题。
- 本目录脚本为脱敏参数化副本，仅通过 `py_compile` 语法检查；实际执行日志/结果见证据分支。
