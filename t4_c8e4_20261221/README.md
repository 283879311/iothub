# T4 小程序自检报告证据（2026-12-21 16:43:42.379）

- 日期：2026-12-21
- 来源：微信小程序 T4「BLE 小程序验收自检报告」粘贴文本（用户提供）
- 设备：`IotHubBLE-C8E4`（Android BLE deviceId / MAC 已脱敏为 `<redacted-device-mac>`）
- 环境：Android / Android 17 / 微信 8.0.81
- 固件：`1.3-24485527-dirty` / `build_sha 741022d8d`（与 R-01/R-03 复用镜像一致）
- 会话：#4；链路统计：写分片 20B、通知分片 5–20B（均 19B / 339 片）、断链 主动 2 / 被动 3、扫描启动 9 次
- 结论：**FAIL（不可签收）**。PASS 3 / FAIL 1 / NOT_RUN 18 / INCOMPLETE 2 / BLOCKED 1；首个失败为 #4 `10 次 network.scan` 第 1 次 timeout。

## 1. 证据范围与缺口

本目录包含：

- `report_redacted.txt`：报告原文（脱敏：仅替换 Android BLE MAC），未修改判定、耗时、ID 或说明文字。
- `README.md`：本说明与源码核对结论。
- `HANDOFF_TO_CODEX.md`：给开发方的交接摘要。

**未包含、也不得声称已留存：**

- 小程序调试页逐条报文/分片原始日志（报告明确写明「环形缓冲保留最近 600 条原始报文，全文未随报告导出」）。
- 设备串口（UART0 控制台 / UART1）日志：本轮报告生成前后本机工作区、`/tmp`、`artifacts/`、`docs/` 未发现 16:43 前后的串口采集文件；当前也没有持有 `/dev/ttyUSB*` 的采集进程。因此**无法从设备串口确认**设备是否收到 `network.scan`、扫描是否开始/卡住、是否发生 `central disconnected`、以及断链原因码。
- 小程序版本/提交号：报告头未记录客户端版本或提交；仅记录 Android/微信版本。

因此，以下结论区分「报告可确认」「源码可确认」「尚需设备串口/原始 BLE 日志确认」。

## 2. 报告可确认的事实

1. #1–#3 PASS（断开后重新广播 1.2s / 4 特征 / CMD 通知 +15 片、DATA 回环 20B 一致）。
2. #4 第 1 次 `network.scan` 失败：`timeout 等待设备响应超时`；随后自动重连两次扫描共 26s 未发现 NUS 设备。
3. 本批报文留档：9 条（日志序号 29–37），tx 5 / rx 4；`tx id 15,16,17,18,19`，`rx id 15,16,17,18`；`tx 19` 无配对 rx。
4. 报告给出的失败成因文字为「链路已断（无断连事件，连接态滞后）」，但该文字是客户端归类结果，非原始断链事件证据。

### 报文 ID 对应关系（按本地小程序源码核对）

对照本地小程序副本 `0e31e80` 的 `utils/acceptance.js` / `utils/link.js` / `utils/protocol.js`（工作区 `/tmp/wx-pc-wt`；T4 页面行为与报告文字一致）：

- #1 断开后自动恢复链路（`scanDisconnected`）执行一次 `auth.login` → 批次内 `tx 15 / rx 15`
- #3 `checkNotify`：`device.info` → `tx 16 / rx 16`；`data.loopback(true)` → `tx 17 / rx 17`；`data.loopback(false)` → `tx 18 / rx 18`
- #4 `checkScanRepeat` 第 1 次 `network.scan` → `tx 19 / 无 rx`

`tx` 日志在分包写入成功后才记录（`protocol.js` `_transact`）；因此 tx 19 说明请求字节已提交到 BLE 写，30s 内未收到匹配响应（`TIMEOUTS['network.scan']=30000`）。仅凭本批摘要不能区分「设备未收到/未执行」「设备执行但响应未发出」「链路在等待期间断开导致响应丢失」。

## 3. 客户端侧可确认问题（供小程序仓处理，不是固件证据）

1. **`classifyScanTimeout` 归因窗口过窄，会产生报告中的误导文案。**
   本地源码 `utils/acceptance.js:1231-1247`：`link_down` 文案为「链路已断（无断连事件，连接态滞后）」。但 `checkScanRepeat` 在超时后才取 `sA = ble.snapshot()`，`await sleep(4000)` 后取 `sB`，用 `(sB.disconnects - sA.disconnects)` 判断是否断链（`utils/acceptance.js:1335-1345`）。如果断连事件发生在 30s 命令等待期间（超时之前），`dDisc=0` 且 `ble.connected=false`，就会落入 `linked === false` 分支，被写成「无断连事件」。报告中「无断连事件」不能作为「整个扫描窗口没有断链事件」的证据。建议在发送命令前记录断开计数/连接代次，并用整个命令窗口的增量归类。
2. **失败提示中关于「订阅态僵尸链路」的描述已过时。**
   `utils/link.js:225-227` 仍写「固件看门狗又被订阅豁免挡住」「rx_age_ms>90000」「adv_retry_count 恒 0」。当前固件 `main/bt_gatts_nimble.c:84-89,507-560` 的订阅态回收阈值为 `APP_BLE_IDLE_TERMINATE_SUBSCRIBED_S=300`，未订阅为 90s，且按双向静默（最后 GATT 写、最后 notify 成功、连接时刻三者最大值）触发；订阅态已不是硬豁免。26s 自动重连窗口远小于 300s，因此「自动重连 26s 扫不到」本身不能证明看门狗失效；若手机栈半开保持 ACL，设备在 300s 内保持 conn=1/不广播属于当前设计行为，需靠手机侧重启蓝牙或等 300s。该提示应更新为 300s 语义并记录 `conn`/`rx_age`/`idle terminate` 串口行。

## 4. 固件侧核对（待串口证据闭环）

镜像 `741022d8d` 对应 R-01 候选（`main@24485527` + R-01 补丁；R-03 复用），当前主线 `main@4b6c4364` 的相关路径如下：

- `main/cmd.c:2820-2845`：`network.scan` 仅在 BLE 源可用；先检查 3s 扫描节流（`busy`），再调 `app_wifi_perform_scan_command_ex`；owner 忙映射 `conflict`，其余失败映射 `wifi_scan_failed`。
- `main/wifi.c:4215-4244`：`app_wifi_perform_scan_command_ex` 依次：`app_wifi_claim_auto`（非阻塞）、`app_wifi_wait_connect_task_idle(15000)`、`app_wifi_scan_lock()`（20s 有界）、`app_wifi_perform_scan_impl()`。
- `main/wifi.c:4138-4200`：`app_wifi_perform_scan_impl` 使用默认 active scan time（DEF-SCAN-002），`esp_wifi_scan_start(..., false)` 非阻塞启动，等 `SCAN_DONE` 最多 15s；超时停扫并返回 `ESP_ERR_TIMEOUT`（日志 `scan: not done in 15s — stopped (BLE coexistence starvation?)`）。
- 上述排队/等待链最坏耗时可能超过客户端 30s 超时（15s 连接任务等待 + 20s 扫描锁 + 15s 扫描实现），但这只是源码路径上限分析，是否在本轮发生必须由串口日志确认，不能直接判定为缺陷。
- 设备收到并分派命令时 `main/ble_cmd.c:474-476` 会打印 `rx v1 cmd=network.scan id=19`；链路断开时 `main/bt_gatts_nimble.c:301-303` 打印 `central disconnected (reason=0x..) conn=.. duration_ms=..`；订阅态超时回收打印 `idle terminate conn=.. idle=..us subscribed=..`（`main/bt_gatts_nimble.c:547-549`）。下一轮复现应至少采集这些行与 `wifi` scan 行。

**当前结论：报告只能确认 tx 19（首次 network.scan）30s 无响应和随后的客户端重连失败；既不能确认是固件缺陷，也不能归因为旧的「订阅态豁免」或确证无断连事件。根因需原始 BLE 报文与设备串口日志补齐后再判定。**

## 5. 复现/补证建议（需另行设备授权）

1. 使用同一设备/镜像（`IotHubBLE-C8E4`、`1.3-24485527-dirty`/`741022d8d`），先按 AGENTS §6 重新探测 `/dev/ttyUSB*` 映射与设备身份。
2. 手机与设备对时，采集设备 UART0 控制台（单一读者），覆盖 #3 末尾到 #4 失败后至少 60s；记录 `rx v1 cmd=`、`wifi` scan start/done、`scan: not done in 15s`、`central disconnected`、`idle terminate`、`adv watchdog` 行。
3. 同时保留小程序调试页原始 BLE 日志（特别是 id 19 的发送分片与之后所有通知/断连事件），并记录客户端版本/提交。
4. 若串口显示 `rx v1 cmd=network.scan id=19` 但无响应，再检查扫描等待链与 BLE/Wi-Fi 共存；若没有该行，先查 BLE 写入/链路；若出现 `central disconnected (reason=0x208/0x222)`，按断链/共存方向定位。
5. 复现后恢复现场并记录设备最终状态；不修改未授权配置。

## 6. 脱敏与操作边界

`report_redacted.txt` 由聊天粘贴文本整理，仅将报告中的完整 Android BLE deviceId/MAC 替换为 `<redacted-device-mac>`；不包含真实口令、token 值、真实 SSID、设备 IP、BSSID、NVS 或原始串口日志。报告中的设备名尾号 `C8E4` 与固件 build_sha 保留用于身份核对。本证据整理过程未连接设备、未打开串口、未修改设备配置或状态，也未修改生产源码、Contract 或台账。
