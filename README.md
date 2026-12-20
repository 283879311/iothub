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

阻断原因：指定 DP-05 提交基于 `bab82b4e`，未包含 `e9c42d85`（M2-02 DHCP DNS 清除回归修复）。**更正（2026-12-19）：`e9c42d85` 当时尚未合入 `main`；`main` 仍为 `bab82b4e`，该修复位于独立分支 `fix/m2-02-dns-clear-regression-20261213`，本轮已按要求推送为 `fix/dp05-dhcp-dns-20261219`。**本机日志复现 `apply_failed stage=dhcpc_dns_clear err=ESP_ERR_ESP_NETIF_INVALID_PARAMS`，随后 `net_config_state=offline_pending_config`、`wifi stopped, BLE rescue only`，MQTT 为 `waiting_sta_ip`。

已在隔离工作区仅 cherry-pick `e9c42d85` 构建候选镜像（`1.3-ae607a1f` / `build_sha 3eda2ed64` / BIN SHA-256 `59bb4a29…`）；第一轮时未烧录。**第二轮已获授权并部署该镜像，结果见 `round2/`。**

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

## 第二轮验收（2026-12-19 晚，追加）

- 部署：`fix/dp05-dhcp-dns-20261219 @ ae607a1f`（`1.3-ae607a1f` / `build_sha 3eda2ed64` / BIN SHA-256 `59bb4a29…`），保留 NVS，仅写 `0x10000`。
- 结果：A 启动/C DHCP/MQTT 等通过；B 六向 20/256/600×10 PASS，但扩展 4096 B 暴露 UART TX 丢弃与 MQTT 聚合重叠缺陷；D 自定义 MQTT 与 ThingsBoard 共享属性/遥测通过，ThingsBoard RPC v1 经标准 REST 包装不可用；E01A 第 29 轮并发失败、E01B 50/50 PASS；E02 拥塞恢复通过；F01 UART 4096 失败、F02/F05/F07/F08 复测通过（细节见报告）；G 原配置恢复通过，10 分钟在线观察见 `round2/phase_g_r2_observation.json`。
- 第一轮失败记录（本目录根文件）保持保留；第二轮证据全部位于 `round2/`，包含 `firmware_r2_manifest.json`、`result_summary.json`、各阶段结果与 `SHA256SUMS`。
- 更正：第一轮 `observation_ble_conn_timeout.txt` 中的约 14.6 s 观察与脚本关闭过程相关；第二轮复现确认 BLE 连接在约 **40.0 s**（连接参数更新过程超时，reason `0x222`）断开，详见 `round2/ble_40s_timeout_observation.txt`。

## 第三轮验收（2026-12-20 上午，追加）

- 部署：`ae607a1f` + 本地未提交增量补丁 `DP-05AB-ae607a1f.patch`（`1.3-ae607a1f-dirty` / `build_sha 350f3752c` / BIN 1,182,544 B / SHA-256 `5a528622…`），仅写 `0x10000`，保留 NVS；原工作区与生产源码未改，候选源码补丁未推送、未合入 `main`。
- 结果：A 启动/身份/配置保持 PASS；MQTT↔UART 4096 B 在 115200/9600 复测各 10/10 PASS，D01、F05、F06 PASS，BLE→MQTT 3/3 PASS；**MQTT→BLE 4096 B 0/2 FAIL**（实收 3840/4093 B，`notify failed rc=0x6`，D5），F01 整体 PARTIAL/FAIL；E01A/E01B 各 100 轮（合计 200 轮，超过计划合计 100 轮下限）零缺失/零额外，MQTT 上行 60,000 B 与 `dp_enq_bytes` 增量 60,000 B 一致、DUP=0；E02 最终轮加压/恢复/管理命令/无旧字节/无重启 PASS（保留 D5 间歇管理命令 GATT `Insufficient Resource` 记录）；G 配置恢复 PASS，10 分钟在线观察见 `round3/phase_g_r3_observation.jsonl`。
- D1/D2（第二轮 UART/MQTT 缺陷）第三轮复验通过；D3 未重测（仍按约 18 s 重连 BLE 规避，待 DP-06）；D4 仍 `NOT_COVERED`；新增 **D5**（BLE 通知资源不足/短写丢字节）；首轮 MQTT→UART 4082 B 保留为观察项 O1。
- 第三轮脱敏证据全部位于 `round3/`（`README.md`、`result_summary.json`、`firmware_r3_manifest.json`、各阶段 JSONL/摘要、`phase_r3_pipe_snapshots.json`、`phase_r3_puback_epoch2.jsonl`、`SHA256SUMS`）；第一、二轮证据与记录保持保留。
## 第四轮 DP-06A 验收（2026-12-20，追加）

- 部署：`ae607a1f` + 本地未提交增量补丁 DP-05AB + DP-06A（`1.3-ae607a1f-dirty` / `build_sha a86e6ce8f` / BIN 1,183,504 B / SHA-256 `bd77dd72…`），仅写 `0x10000` 保留 NVS；原工作区与生产源码未改，候选源码补丁未推送、未合入 `main`。
- 结果：A 启动/身份/配置保持 PASS；F01 **PASS**（MTU 256；MQTT→BLE 4096 B 30/30、UART→BLE 4096 B 30/30、BLE→MQTT 10/10、BLE→UART 10/10，逐字节一致、无收尾/未选端多余，逐通知明细留存；30+30 阶段 `pipe[1] tx=245760=60×4096, drop=0, busy_timeout=0`，`ble_tx deferred=441 partial=26 resumed=441`）；F05/F06 **PASS**（含取消/恢复订阅串口确认复测 3/3）；E02 **PASS**（UART→BLE 8192 B 突发 3/3，管理命令期间/之后全部成功，恢复 256 B 精确）；E01A/E01B 各 100 轮 **PASS**（目标 60,000 B 与 `dp_enq_bytes` 增量一致、DUP=0）；115200/9600 UART↔MQTT 4096 B 各 10/10 **PASS**；G 恢复 + 10 分钟在线观察 **PASS**（40/40 TB HTTP 200、10/10 BLE 采样、无重启/断线）。
- D5 第四轮复验通过：未出现 `notify failed rc=0x6`、`msys out of mbufs` 或 BLE GATT `Insufficient Resource`；`ble_tx` deferred/partial/resumed 与 `pipe` 计数按启动段留存。D3 长连接与 D4 ThingsBoard RPC 按计划另行推进（本轮未重测）。
- 第四轮脱敏证据全部位于 `round4/`；第一至三轮证据与记录保持保留。
## 第五轮 DP-06B 验收（2026-12-20，追加）

- 部署：`ae607a1f` + 本地未提交增量补丁 DP-05AB + DP-06A + DP-06B（`1.3-ae607a1f-dirty` / `build_sha 15930a89a` / BIN 1,183,552 B / SHA-256 `19f0c15e…`），仅写 `0x10000` 保留 NVS；原工作区与生产源码未改，未合 `main`。
- 结果（当前主机参数 50ms/0/6000ms）：单一 BLE 物理连接 **1808.355 s**（设备 `duration_ms=1808355`，计划断开 reason `0x213`）；60 s 静默后通信正常；1–11min 598×64 B（38,272 B）UART→BLE 持续通知逐字节一致、598 条通知、597 s 无 GATT 命令；11–30min 22/22 管理命令成功（最大 1813.8 ms）、11/11 4096 B 样本精确；无 idle terminate/意外断链/重连/重启；`pipe[1] tx=83328 drop=0 busy_timeout=0`、`ble_tx deferred=53 partial=25 resumed=53`；G 最终配置与在线核验 `overall_ok=true`。
- **环境差异已解决**：Run1 初始参数 `50000us/0/6000ms` 源于主机内核残留 per-peer MGMT 参数；root 侧 `btusb` unbind/bind 后恢复 `45000us/0/420ms`。Run2 在原 45/420 触发条件下单一连接 `duration_ms=1806706`，598×64 B、11×4096 B、22/22 管理命令全部通过，计划断开 `0x213`，原触发条件已直接覆盖；详见 `round5/phase_r5_environment_override.md`。
- 第五轮脱敏证据位于 `round5/`；前四轮证据与记录保持保留。
