# MQTT 架构与验收总览

> **文档状态：CURRENT（MQTT 唯一维护入口）**  
> 固件基线：1.3。当前行为以源码、`contract/v1/` 和本文件链接的专项证据为准。

## 1. 职责与边界

[WIFI-02](../protocol/WIFI-02.md) 将正式链路的服务验证与 STA 重连分开。ThingsBoard 客户端属性 `sta_ssid` 表示已保存主网，`connected_ssid` 和 `connected_profile` 取实际关联快照。失联期间的旧属性须结合在线状态和时间判断，恢复 MQTT 后随属性发布更新。自定义 MQTT 维持旧属性集合。

- 云端链路使用 ThingsBoard MQTT，承载遥测、共享属性/状态同步和受限 RPC。
- 命令层仅执行 v1。ThingsBoard RPC 传输层支持直接传入 v1 或使用第 4.3 节的平台包装。裸 v0 参数和旧方法别名仍拒绝。
- MQTT 来源遵循 command source policy，不拥有 BLE 专属的本地网络管理权限；配置域允许范围以 `contract/v1/` 和当前实现为准。
- 配置持久化成功、Wi-Fi STA/IP 状态、MQTT 运行态连接状态是不同事实，不能互相替代。
- MQTT 配置读取通过 C 锁快照，Wi-Fi 运行态通过 W 锁快照；两份快照先后独立取得，**不构成跨域原子快照**。

## 2. 当前维护入口

| 内容 | 权威入口 |
|---|---|
| MQTT 职责、边界与当前缺口 | 本文 |
| MQTT 配置/运行态快照实施证据 | [运行态与 config 同步复核](../reviews/MQTT/MQTT运行态与config同步复核_2026-11-15.md) |
| CMD-15 任务状态、验收阶段与授权边界 | [CMD 当前任务台账](../status/CMD任务台账.md) |
| v1 字段、状态、错误码、来源权限 | `contract/v1/` |
| 命令注册、来源白名单与 operation owner | [CMD 共享命令架构与权限边界](CMD共享命令架构与权限边界.md) |
| 网络事务、Wi-Fi owner 与静态 IP | [Wi-Fi owner fencing 主文档](WIFI-OP-RESOURCE-RACE_主文档.md) |
| BLE 本地管理通道 | [BLE 架构与验收总览](BLE_架构与验收总览.md) |

## 3. 当前运行态快照与 CMD-15

- **R1/R2**：MQTT 配置读取集中到 `app_mqtt_cfg_snapshot()`，在 C 锁内复制，锁外构造 URI、属性和状态数据。
- **R4**：Wi-Fi 的 `sta_has_ip/sta_ip` 读取集中到 `app_mqtt_wifi_snapshot()`，在 W 锁内复制。
- C 与 W 不嵌套；按顺序分别取快照。既有 `M→W` 路径不变，不新增 `W→M`。
- 交给 esp-mqtt 的 token 使用模块静态快照缓冲 `s_token_snap`，不直接指向可被配置更新覆盖的全局配置字段。
- R3（pending/deferred 可观测字段）未实施；R5（esp-mqtt 凭据字符串复制语义专项确认）未授权/未完成。
- R1/R2/R4 当前为 **TEST_PENDING**：联合验证阶段 1 构建、阶段 2 host tests 按执行方报告通过；阶段 3 设备回归未授权/未执行。不得写成整体验收 PASS。

具体任务状态、报告限制和后续授权依赖只在 CMD 主台账维护，避免在 MQTT 文档重复维护第二份任务表。

## 4. ThingsBoard 属性与数据面边界

- **绑定信息**。M1-04 只在 ThingsBoard 模式订阅 `v1/devices/me/attributes/response/+`。匹配该订阅的 SUBACK 后向 `v1/devices/me/attributes/request/<id>` 发布 sharedKeys 请求。六项为 `app_device_uuid`、`app_api_host`、`app_api_port`、`app_api_tls`、`app_device_name`、`app_binding_version`。更新事件可能只有一个字段，因此变更触发整组重读。仅当前配置代次、当前客户端、最新挂起请求的非保留响应可更新缓存。响应的 shared 对象不送数据管道。
- **缓存**。配置模块在配置锁下管理独立的 `iothub/tb_app_v1` NVS 记录，保持 runtime_cfg v11 布局。后端、主机、端口、TLS 或设备凭据变化时，旧记录与旧客户端代次失效。启动时按上述连接信息的摘要核对缓存来源。相同快照不重复写入，持久化失败保留内存结果，下次有效响应再试。空响应对象或空 shared 清空绑定。缺少必需字段、格式异常或未收到响应时保留最近有效值。切换平台或撤下绑定时应在平台一次清除全部六项并确认设备已同步，手机现有授权需另行撤销。
- **兼容性**。未增加任务、队列、GATT 特征或自定义 MQTT 主题。默认只查询公开属性。M1-05 测试构建另请求 app_api_key，单独保留在 RAM，不写入离线缓存、不参与遥测或数据转发。平台写空字符串触发重读并清除，撤销已分发的 Key 仍需在平台完成。详见 [BLE 命令协议规范](../protocol/BLE命令协议规范.md) 和 [Contract](../../contract/v1/commands.json)。
- **实时下行**。ThingsBoard 的 `v1/devices/me/attributes` 只转发实时更新中的顶层 `data`。首片带 RETAIN 标记的属性、`v1/devices/me/attributes/response/+` 初始快照均不转发。连接建立时不再请求历史 `shared.data`。上行使用 `v1/devices/me/telemetry` 的 Base64 `data`。自定义 MQTT 原始字节主题和两种后端的 v1 RPC 保持原格式。
- **分片与 BLE 换订阅**。自定义下行和 ThingsBoard 实时属性在带主题的首片一起记录 MQTT 来源路由代次和 BLE DATA 订阅代次。无主题的后续片沿用原值。重组期间路由变化按原有规则淘汰整条旧输入。仅 DATA 订阅改变时，原消息仍可交给有效的 UART1 目标，旧 BLE 分支不向新订阅发送。RPC 不经过数据管道。
- **兼容影响**。依赖初始同步的上位机需在设备在线后明确下发新数据。离线期间写入的 data 不由固件主动补取。重复的实时更新仍按多次输入处理。回退到旧固件会恢复初始同步，须先确认历史值可再次执行。
- **上行顺序**。管道用零等待方式检查连接和聚合区，按整块接受或返回暂忙。聚合区为 512 B，最多保存一个 256 B 满包及同次输入的短尾。满包唤醒原有 `mqtt_dp_flush` 任务，尾部在 250 ms 无通知时处理。仅该任务对数据面调用 SDK，使用现有客户端借用和归还流程。满包成功后再移出前缀。新会话不复用旧满包或尾部。
- **有限等待**。聚合区满包未结算或正在重试时，管道保留原队头的 MQTT 目的位并轮询其他来源。已经接受的扇出不重发。outbox 超过 4096 B 或 SDK 明确返回容量不足 `-2` 时，发送任务每次让出一个节拍，首次暂忙起预算 2 秒。其他错误或超时丢弃该批，包括与满包关联的尾部。预算无法中断已进入 SDK 的阻塞调用。慢目标仍会使同源后续数据等待，持续过载可能溢出。
- **统计口径**。`pipe[2] tx` 计本地接受量，`drop` 计未接受量。PUBACK 日志的 `dp_enq_bytes` 计进入 SDK outbox 的累计原始字节，`dp_fail_bytes` 计本地已接受但未成功入 outbox 的累计原始字节。按同一启动段、聚合区排空且计数刷新后的差值核对。等待中的数据仍可能造成暂时差额。验收仍以目标端逐字节比对为准。
- **重投边界**。ESP-MQTT 的排队时间可能占用默认 1 秒重投窗口。客户端 QoS 1 重投超时设为 5 秒，与网络超时相同，也影响遥测和 RPC 回包。首次发送、命令 ACK 等待、主题和载荷格式不变。丢失确认时仍可能重投。两个相同的应用输入都应传递，固件不按内容去重。
- 历史 QoS0/store=false 漏发问题已有修复记录，改为 QoS1/store=true；历史 6 分钟、1KB/s 测试报告 0 丢失、outbox 0、2,140 PUBACK。该结果仅适用于当时镜像和负载，不代表当前版本回归。
- MQTT 发布计数需区分 telemetry 与全部发布：历史 `total_published` 实际只在 telemetry 分支递增，不能当作全量 PUBACK 计数。

上述未验收边界不得标记 PASS；测试范围和结论以对应报告为准。

### 4.1 自定义 MQTT 连接与主题（以 `main/mqtt.c` 为准）

| 项 | 实现事实 | 位置 |
| --- | --- | --- |
| client_id | `iothub-<STA MAC 12 位大写十六进制>` | `app_mqtt_build_client_id` |
| keepalive | **45 s**（由 15 s 上调，减少 PINGREQ 与无响应断连） | `mqtt_cfg.session.keepalive` |
| 遥测上行 | `iothub/telemetry` | `app_mqtt_telemetry_topic` |
| RPC | `iothub/rpc`（订阅同一自定义 topic） | `app_mqtt_rpc_topic`、`app_mqtt_apply_command` |
| 共享属性 | `iothub/attributes`；响应 `iothub/attributes/response/+` | `app_mqtt_attributes_topic`、`app_mqtt_event_handler` |
| 数据面上行 / 下行 | `iothub/{mac}/data/up` / `iothub/{mac}/data/down` | `app_mqtt_build_data_topics` |

- `{mac}` 与 client_id 使用同一 STA MAC；主题按设备隔离，不等同于租户隔离。
- 本节记录的是**实现事实**；对外字段、错误码与权限仍以 `contract/v1/` 为准。两者不一致时先登记差异，不在本文单方修改。

### 4.2 UART1 远程配置

ThingsBoard 的 `v1/devices/me/rpc/request/<id>` 和自定义 `iothub/rpc` 均通过 v1 `config.set` 改参。串口参数变更并保存后，先尝试向 `v1/devices/me/rpc/response/<id>` 或 `iothub/rpc/resp` 发布回复，再安排延迟重启。事件任务不等待 PUBACK。若响应丢失，重连后先读取保存值和驱动值。原始数据主题和共享属性不作为改参入口，MQTT 仍不能调用 `uart.send`。参见[上位机协议](../protocol/BLE命令协议规范.md)第 4.3 节。

### 4.3 ThingsBoard 双向 RPC（DP-07）

[ThingsBoard RPC](https://thingsboard.io/docs/reference/mqtt-api/rpc/) 在 MQTT 主题中分配请求号，消息体使用 `method` 和 `params`。通过平台双向入口调用时，将完整的固件 v1 请求作为对象传入 `params`。例如在已验证的自建实例上，通过 `POST /api/rpc/twoway/{deviceUuid}` 发送下列只读请求。地址和认证由平台客户端管理。

```json
{"method":"config.get","params":{"id":"dp07-read","version":"1.0","cmd":"config.get","args":{"domains":["datapipe","uart"]}}}
```

平台以 `v1/devices/me/rpc/request/31` 下发时，固件回复 `v1/devices/me/rpc/response/31`。成功响应体直接包含 `id="dp07-read"`、`ok=true` 和 `data`，不再包一层 params。实际平台请求号由平台生成。业务 id 从内部请求读取，不使用外层 id 或主题号。HTTP 请求到达平台后仍须检查业务响应。

| 路径 | 处理行为 |
|---|---|
| 原生 v1 | 顶层存在 version 即使用顶层，错误版本或格式不再尝试内层。自定义 MQTT 仅处理原生 v1 |
| ThingsBoard 包装 | 仅当顶层缺少 version 时展开一层对象 params。要求 method 为字符串，按大小写与 params.cmd 完全一致。允许其他平台元数据 |
| 无字符串版本 | 继续返回旧拒绝格式 `{"success":false,"error":"unsupported_version"}`，若顶层有数字 id 则随拒绝回显。旧参数、字符串化 JSON、递归包装均不执行 |
| 已识别版本 | 检查完整载荷的 U+0000 转义及业务 id。命中或 id 非法时返回 invalid_argument，省略 id 且不占限频。继续使用同一个 200 ms MQTT 限频窗口，之后检查版本和命令。方法不符用 invalid_argument |
| 指令执行 | `app_mqtt_execute_v1` 按 MQTT 权限调用原有分发器。不得借包装调用 BLE 专属命令或修改受限配置。原有回包、持久化和重启顺序保持 |

分片组装和后端分流先于命令解析。请求主题后缀必须是一个非空层级。主题不匹配或 JSON 解析失败时不执行、不回包。共享属性和原始数据主题仍只进入各自的数据路径。适配器只借用 cJSON 子对象，结束时统一释放根对象，无二次序列化、额外接收队列或独立命令任务。载荷上限按整份消息计算。

路由与串口调用示例见[协议说明](../protocol/BLE命令协议规范.md)第 2.1 节。回退至 DP-06B 时，原生 v1 可继续使用，平台包装请求将被拒绝。配置存储格式不变，回退固件不会还原已保存的字段。

### 4.4 ThingsBoard 后台 OTA

[OTA-01](../design/OTA/ThingsBoard_MQTT_OTA_2026-12-30.md) 复用属性响应订阅，等待有效 SUBACK 后独立查询固件信息。绑定与 OTA 使用不同请求编号，快照不得进入业务数据管道。当前固件版本经遥测上报。自定义 MQTT 不接入 OTA。

OTA-08 在普通首次查询超时后最多补查两次。属性编号分配、固件请求编号与补查余量由 MQTT 运行态锁保护，SDK 入队在锁外。响应解析完成后再在锁内核对编号和有效期，防止旧响应覆盖刚发出的补查。云绑定、实时变更与启动事务沿用各自的查询策略。

OTA-02 在同一连接订阅固件响应和错误。完整的正长度 MQTT 消息复用现有 4096 B 接收区，零长度固件消息单独处理。当前请求以完整主题匹配，二进制内容不解析为 JSON，不送业务管道。超时检查复用遥测任务。下载状态及摘要操作在 MQTT 运行态锁内串行化，SDK 入队在锁外完成。无独立下载任务。

OTA-03 安装版复用串行回调。分区写入完成后才请求下一块，结束校验后用新请求号重新获取目标。锁内登记操作，锁外执行 Flash IO，锁内处理完成或取消，最后在锁外向 SDK 入队。停机与写操作交错时先标记取消，待调用返回后释放句柄。确认切槽的调用已发出时，以 SDK 返回值判断是否需要重启。仅安装版 ThingsBoard MQTT 任务栈为 7168 B。

OTA-06 在 MQTT 锁内取得计数快照，锁外格式化进度并入队。仅在跨越 5% 档位和状态变化时发诊断，不重复发布 DOWNLOADING。接收期最高 95%，完整校验通过才报 100%。沿用现有主题与分块流程。

OTA-04 安装版只用 ThingsBoard MQTT。断链或刷新分配时作废快照与待确认消息号。属性响应须与当前请求匹配。终态复用现有 QoS 1 发布事件驱动，等对应消息的 PUBACK 再清理成功记录或保留失败抑制。MQTT 入队、NVS 提交及读回均在运行态锁外。平台页面结果另需实测。

## 5. 仍需保留的风险与证据

- **F2 stop 位来源：UNKNOWN**。现有 R-NET 证据未闭合 stop 位完整来源链；不能推断为已定位缺陷或当前必然复现。后续取证需单独授权。
- **测试 Broker 安全结论仅属历史环境**：2026-11-06 曾发现匿名连接、公网主题读写及 Dashboard 暴露风险；不能据此断言该主机当前仍暴露或由本项目控制。原始探测记录保留在归档目录。测试 Broker 不具备 ThingsBoard token、设备主题隔离和属性响应语义，不能替代 TB 验证。
- `app_wifi_sta_config_updated()` 是否无调用者仍由 CMD-12 全仓审查闭环；在完成前保持 UNKNOWN，不据旧 backlog 删除函数。
- 历史证据：[MQTT v1 38/40 真机回归](../archive/2026-11/MQTT_v1_真机回归报告_2026-11-05.md)、[DEF-MQTT-003 R1–R4 设备报告](../archive/2026-11/DEF-MQTT-003_设备验收报告_2026-11-05.md)、[DEF-MQTT-001/002 r2b 设备报告](../archive/2026-11/MQTT受理回包竞态_设备验收报告_r2_2026-11-05.md) 均限定于原镜像和用例范围，不代表当前固件 1.3 的整体 PASS。

## 6. 维护规则

- MQTT 命令协议、字段和权限只在 `contract/v1/` 维护。
- CMD-15 的任务状态只在 CMD 主台账维护；MQTT 本文只保留当前模块边界和验收缺口。
- 历史设备结果必须连同原设备、镜像、用例范围解释，不得外推。
- 文档整理不授权配置写入、设备操作、broker 变更或新的 MQTT 验收。
