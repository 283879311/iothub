# STAB-01 · Wi-Fi/MQTT 在线稳定性观察

2027-01-01 事件；2027-01-02 登记 · 独立稳定性观察（HISTORICAL / IN_PROGRESS，根因未确定）。本项与 M1-12 功能验收分开处理；仅整理 1.3.8 升级前离线、打开串口采集触发复位后恢复的现场事实，并执行 24 小时 ThingsBoard 只读被动观察。未修改生产源码、CAS、ThingsBoard 规则链或固件功能；未重新连接设备、未解析 coredump、未清除 Flash。本文不含 SSID、IP、BSSID、设备 MAC、MQTT client_id、平台地址、口令或 token。

## 1. 结论摘要（升级前离线事件）

- 1.3.8 升级前平台预检阶段设备离线、RPC 无响应；具体离线起始时间、供电/网络/broker 状态和原因均未记录，**根因未确定**。
- 2027-01-01 17:04:31 启动只读串口采集时，打开 `/dev/ttyUSB0` 后串口日志以 `rst:0x1 (POWERON_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)` 开头；设备随后以 `1.3.7`（`build_sha=07b335247`）正常启动，约 10.9 s 后 MQTT 重连，17:04:56 的升级前只读基线读取成功，之后 ThingsBoard 1.3.8 OTA 正常完成。
- 这次恢复是通过串口打开触发的上电复位后重新启动实现的；复位前没有串口、供电或网络侧证据，不能把它解释为“已定位并修复根因”，也不能证明设备在无复位情况下能否自行恢复。
- 复位后的首段串口日志（到 OTA 引起的 `SW_CPU_RESET` 前）未出现 panic、Guru、看门狗超时或断言信息；复位原因在日志中为 `POWERON_RESET`。
- 启动日志显示 Flash `0x3e0000` 存在既存 coredump（26,272 B，checksum correct），两次启动均被识别；该项未读取、未解析、未清除，来源与本轮离线事件的关系均未知。2026-12-29 的 HW-BLE-02 观察中已记录同类既存 coredump（同大小/地址），说明它不是本次新产生的唯一线索。

## 2. 事实时间线

| 时间 | 事实 |
|---|---|
| 升级前（17:04 前） | 设备对平台预检无响应/离线；没有保留该阶段的原始预检日志，最后在线时间及当时无线路由/平台/供电状态未取证。 |
| 17:04:31 | 启动既有只读串口采集（115200 8N1）；打开端口后，日志从 `POWERON_RESET` 启动日志开始。 |
| 17:04:33 左右 | `1.3.7`（ELF 摘要前缀 `07b335247`）从 `ota_0`（offset `0x10000`）启动；配置加载、Wi-Fi STA 启动正常。 |
| 启动约 5.9 s | Wi-Fi STA 关联成功（日志）；约 8.5 s 获得 IP，约 9.2 s 启动 MQTT，约 10.9 s `MQTT connected`。 |
| 17:04:56 | 只读基线读取成功：`device.info` 为 `1.3.7` / `07b335247`，MQTT `connected=true`，Wi-Fi 在线；设备已恢复可访问。 |
| 17:05:10–17:09:06 | ThingsBoard 1.3.8 OTA 下载、校验、切槽、重启确认完成；期间的 `rst:0xc (SW_CPU_RESET)` 为 OTA 切槽后的软件重启，与 17:04:31 的上电复位不同。 |
| 17:09 之后 | 1.3.8 启动并确认 OTA；后续 M1-12 配置冲突验收、重启持久化验收均完成，未再出现升级前离线现象。 |

## 3. STAB-01 · 24 小时被动观察方案

### 3.1 执行边界

- 2027-01-02 起连续 24 小时，每 60 秒读取一次 ThingsBoard 已有数据，只读；不发送任何设备 RPC，不连接 BLE，不打开调试串口。
- 不复位设备，不修改设备配置，不重新分配 OTA，不调整平台规则链；即使出现离线先保留现场，避免人为复位掩盖原因。
- 采样记录与结束时摘要落盘到执行环境本地证据；报告和提交中不写 SSID、IP、BSSID、设备 MAC、client_id、口令或 token。

### 3.2 采样字段与平台数据边界

| 观察项 | 平台已有来源 / 处理 |
|---|---|
| 设备在线状态 | 遥测 `active`、`online`；SERVER_SCOPE 属性 `active`、`lastActivityTime`、`lastConnectTime`、`lastDisconnectTime` |
| 遥测新鲜度 | `active/online/current_fw_version/sta_has_ip` 的最新时间戳及相邻间隔 |
| 网络状态 | 客户端属性 `link_generation`、`connected_profile`、`sta_connected`、`sta_has_ip`、`last_disconnect_trigger`、`last_disconnect_generation`；`connected_ssid` 仅用于生成带随机盐的网络指纹，不写明文 |
| MQTT 状态 | 平台可达时的 `lastConnectTime`/`lastDisconnectTime` 变化、遥测心跳连续性、`active/online`；与 Wi-Fi 状态分开标记 |
| 重启判断 | 现有 ThingsBoard 遥测/属性列表中没有 `uptime`、`reset_reason` 字段，记录为不可用（未发送 RPC 获取） |
| 固件版本 | 遥测 `current_fw_version` 与客户端属性 `fw_version` 应为 `1.3.8`；平台现有数据没有 `build_sha` 字段，未用 RPC 补充，构建号 `5aee7e573` 仅作为既有验收基线引用 |

### 3.3 初始平台快照与心跳基线（2027-01-02 19:17 左右）

- 遥测最新点：`active=true`、`online=true`、`current_fw_version=1.3.8`、`sta_has_ip=true`；最新遥测约在核对前 8 秒，前一点间隔 **10.0 秒**，作为正常心跳周期基线。
- 客户端属性：`fw_version=1.3.8`、`sta_connected=true`、`sta_has_ip=true`、`connected_profile=1`、`link_generation=6`、`last_disconnect_trigger=none`、`last_disconnect_generation=0`。
- 服务端属性：`lastActivityTime` 约 19:16:48，`lastConnectTime` 约 18:25:34，`lastDisconnectTime` 约 18:25:32，`active=true`。
- 更正说明：2027-01-02 较早一次核对把 ThingsBoard `/values/timeseries` 返回列表的末项当作最新点，误得“约 16 分钟未更新”；该接口实际返回按时间倒序的数据，取最大 `ts` 复核后最新遥测距核对仅约数秒。STAB-01 监控始终用最大时间戳计算新鲜度与间隔。

### 3.4 异常判定

- 正常心跳周期约 10 秒；超过正常周期 3 倍（>30 秒）无新遥测，记录异常 `NO_UPDATE_3X`。
- 连续 5 分钟（≥300 秒）无新遥测，标记疑似离线 `SUSPECTED_OFFLINE`；恢复后记录中断时长，以及是否在没有人工操作的情况下自行恢复。
- 平台查询 HTTP/解析失败记为 `PLATFORM_QUERY_FAILURE`，不与设备停止上报混为一类；只有平台查询成功且遥测持续陈旧时，才进入设备疑似离线判定。
- 若 `sta_connected=false` 或 `sta_has_ip=false`，另记网络断开观察；若遥测中断但 `sta_has_ip=true`、且服务端 `lastDisconnectTime` 更新或 `last_disconnect_trigger` 变化，另记 MQTT 连接事件观察；所有归因均保留为平台侧观察，不替代根因定位。
- 采样周期为 60 秒，因此异常发现时间分辨率为 60 秒；实际无更新时长按平台最新遥测时间戳计算，不以采样次数代替。

### 3.5 当前状态

- 观察进行中（2027-01-02 起 24 小时）；结束时生成摘要并回报观察结论，期间不阻塞 M1-12 已通过验收的归档，也不启动 1.3.9 或其他固件功能开发。

## 4. 证据边界与未知项（升级前离线事件）

- **未知**：离线时设备是否仍在运行、是否 Wi-Fi 断连、MQTT broker/平台链路是否不可达、是否死循环/看门狗/任务阻塞、是否供电或串口线态异常；缺少复位前串口日志、供电记录、网络抓包和平台侧在线时序。
- **不能外推**：本次没有复现离线、没有对比实验，也没有修改任何生产源码，不能得出“某个固件缺陷已修复”或“串口复位是可靠恢复手段”的结论。
- **复位后的首段窗口**：从 `POWERON_RESET` 到 OTA `SW_CPU_RESET` 前约 255 s，串口日志未见 panic/Guru/WDT/断言；但该窗口是复位后的运行状态，不代表离线发生前的状态。
- **coredump**：`Found core dump 26272 bytes in flash @ 0x3e0000`，`Core dump data checksum is correct`。未读取内容、未判断产生时间；HW-BLE-02（2026-12-29）已在复位后日志中见同地址/大小 coredump。后续如需解析应另行授权，且不得在未归档前擦除。
- **串口打开与复位**：本轮只读采集工具打开端口后出现 `POWERON_RESET`，与既有 CP2102 打开线态触发复位的现场记录一致；但复位前未采集，无法据此反推离线原因。

## 5. 处理决定与后续

1. 暂不修改生产源码，暂不扩展其他配置域 CAS，不调整 ThingsBoard 规则链，不增加新固件功能。
2. 将 STAB-01 与 M1-12 1.3.8 OTA/配置冲突验收分开登记；不影响 M1-12 已完成的验收结论，也不把本观察计入 M1-12 PASS 范围。
3. 若再次发生升级前/运行中离线：优先在不破坏现场的前提下记录最后在线时间、平台设备在线状态、Wi-Fi/网络侧状态与供电情况；如需打开串口、复位、解析 coredump 或修改配置，单独取得授权并记录设备身份和恢复路径。
4. 24 小时观察结束后汇总连通性、异常窗口、恢复时长及平台查询失败/设备停报/Wi-Fi/MQTT 区分结果；待取得明确故障证据后再评估 1.3.9 或修复方案。

## 6. 证据摘要

原始日志与完整证据保留在执行环境本地，未随源码归档。归档时核对的升级前事件摘要：

| 文件 | SHA-256 |
|---|---|
| `pre_serial.log` | `bc5651aab72004019eeb92836e7a7565bb9cab97dedc7c7a13821a6eefd6bf29` |
| `pre.log` | `3f7312c07401e5c6dc1d1b30a6eef39f173f0d9fa3f7d93b5ab45bc057273a18` |
| `upload.log` | `25f6ad5055af0dd371f89364f4393be724cda08c37b4beda2d9a915909f5d9d0` |
| `watch.log` | `3ccb36a4d32549c197f02b0d8482222a3996b1ab399c05cde10d224d3d06bc52` |
| `post.log` | `9fc9358dbd515a35fdf9e4751fd904c26a397d86b1e31b8dd3289d415b4d41b6` |

相关入口：[M1-12 验收报告](../reports/M1-12_1.3.8_2027-01-01.md)、[CMD 任务台账](../status/CMD任务台账.md)。
