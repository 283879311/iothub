# DP-05 三通道数据网关真机验收证据包（脱敏）

- 日期：2026-12-19
- 设备：`IotHub-C8E4`（BLE 名称 `IotHubBLE-C8E4`，完整 MAC/地址已脱敏）
- 指定镜像：`1.3-bab82b4e-dirty` / `build_sha 93bb8365f`
- 指定源码：`test/dp05-gateway-20261219 @ 3f7e9f55295d5a257fb9d16c674dc2b374ddc4e5`（树 `a345c1211ef90263ebd12dc0b50d1f289460edeb`）
- 文档：`docs/dp05-device-acceptance` 中的验收报告
- 脱敏：本目录不包含口令、token、SSID、STA IP、网关、BSSID、设备 MAC、主机蓝牙地址、MQTT client_id 或 NVS 快照；测试凭据只在本地环境中使用。

## 结论摘要

| 阶段 | 验收内容 | 结果 |
|---|---|---|
| A | 设备身份及固件部署 | PARTIAL（身份/前置配置/镜像烧录/配置保留 PASS；60 秒启动检查 FAIL：Wi-Fi `dhcpc_dns_clear` 失败进入 `offline_pending_config`） |
| B | 六向数据转发 | PARTIAL（BLE↔UART 本地方向与 20–4096 B 载荷 PASS；MQTT 方向 BLOCKED） |
| C | UART 参数配置 | PARTIAL（7 种参数组合经 BLE 验证保存/重启/驱动回读/双向收发 PASS；C01-2/4/6 的 MQTT 入口 BLOCKED；C02 全部 PASS） |
| D | MQTT 双后端 | BLOCKED（Wi-Fi 离线） |
| E | 三路并发及拥塞 | BLOCKED（需要 MQTT） |
| F | 重点缺陷复验 | PARTIAL（F03/F04 PASS，F09 由 C01 覆盖；F05 仅部分观察；F06/F10 NOT_COVERED；F01/F02/F07/F08 BLOCKED） |
| G | 原配置恢复及在线观察 | PARTIAL（配置恢复并核验 PASS；10 分钟在线观察 BLOCKED） |

阻断原因：指定 DP-05 提交基于 `bab82b4e`，未包含已在 `main` 的 `e9c42d85`（M2-02 DHCP DNS 清除回归修复）。本机日志复现 `apply_failed stage=dhcpc_dns_clear err=ESP_ERR_ESP_NETIF_INVALID_PARAMS`，随后 `net_config_state=offline_pending_config`、`wifi stopped, BLE rescue only`，MQTT 为 `waiting_sta_ip`。

已在隔离工作区仅 cherry-pick `e9c42d85` 构建候选镜像（`1.3-ae607a1f` / `build_sha 3eda2ed64` / BIN SHA-256 `59bb4a29…`），**未烧录**，等待授权确认。

## 文件

| 文件 | 内容 |
|---|---|
| `result_summary.json` | 阶段结果、阻断原因、候选修复镜像/构建身份、观察项与恢复摘要 |
| `firmware_manifest.json` | 目标镜像与候选镜像身份、提交/树哈希、分区与烧录信息 |
| `phase_a_pre_config.json` | 烧录前配置快照（MQTT/UART/网络选中字段，敏感项已脱敏） |
| `phase_a_boot_failure.txt` | 启动失败串口摘要（SSID/口令长度/MAC/URL 已脱敏） |
| `port_probe.txt` | 串口设备探测摘要（不包含设备 MAC） |
| `phase_b_results.json` / `phase_b_rounds.jsonl` | B 阶段 152 轮结果汇总与逐轮哈希/字节数 |
| `phase_c_results.json` | C 阶段参数组合、重启、驱动回读、收发与异常参数结果 |
| `phase_c_first_run_flake.txt` | C01-1 首次运行单次失败及后续复测通过记录 |
| `phase_f_results.json` / `phase_f_anomaly_note.txt` | F 阶段结果、UART 收发间歇性异常观察 |
| `phase_g_restore.json` | 最终恢复核验（MQTT/UART/路由/回环/运行态） |
| `SHA256SUMS` | 本目录文件 SHA-256 |

原始本地证据（含串口原始日志与脱敏前配置）保存在执行主机 `/tmp/dp05-test/evidence/`，未推送；本包为其脱敏汇总。
