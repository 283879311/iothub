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
