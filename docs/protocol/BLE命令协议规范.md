# BLE 命令协议规范（v1-only，2026-11-04）
> **文档状态：CURRENT**（v1 wire 协议规范；语义以 contract/v1 为准）


> 适用：iothub 固件 BLE CMD 通道、微信小程序/App BLE 客户端。
> 当前固件：v1-only；v0 `method/params` 入口已**彻底删除**（源码、旧方法别名、编译开关均无，2026-11-05）。

> v0 旧版规范不属于当前仓库文档集；历史验收记录中的 v0 命令仅作拒绝路径证据，不再是可用接口。

## 1. 传输

| 项 | 规范 |
| --- | --- |
| Service | `6E400001-B5A3-F393-E0A9-E50E24DCCA9E` |
| CMD RX | `6E400004-...`，客户端写入 |
| CMD TX | `6E400005-...`，设备 notify |
| DATA RX/TX | `6E400002/3`，只走 data_pipe，不混 JSON |
| 编码 | UTF-8 JSON，一条逻辑消息一个对象，`\n` 可作结束符 |
| 分片 | 客户端按实际 MTU-3 分片；保守 20B/片；设备按 512B 行重组 |

## 2. 请求/响应

请求：

```json
{"id":"req-1","version":"1.0","cmd":"device.info","args":{},"token":"<TOKEN>"}
```

- `id`：必填，字符串或数字；响应原样回显。建议 1–64 字符。
- `version`：必填 `"1.0"`；缺失返回 `unsupported_version`。
- `cmd`：必填，见命令目录。
- `args`：必填对象；无参数传 `{}`。
- `token`：受保护命令必填；`auth.login`、`device.info` 不需要。

成功：

```json
{"id":"req-1","ok":true,"data":{...}}
```

失败：

```json
{"id":"req-1","ok":false,"error":{"code":"invalid_argument","message":"..."}}
```

客户端按 `code` 判断，不依赖 `message` 文案。

### 2.1 ThingsBoard MQTT 双向 RPC（DP-07）

以下外层格式仅供 ThingsBoard RPC 使用。BLE CMD 和自定义 `iothub/rpc` 直接发送示例中 params 的对象内容。平台层 method 与 v1 命令名完全相同，params 必须包含完整的 v1 请求。普通 MQTT 来源权限适用。平台请求主题号与 v1 业务 id 分别关联，响应为原生 v1 响应。详见 [MQTT 架构第 4.3 节](../architecture/MQTT_架构与验收总览.md)。

**路由示例**。在已隔离的测试环境中，先查询并保存现场配置。以下两条消息按顺序分别发送，第一条将 UART1 转到 BLE、BLE 转到 UART1、MQTT 转到 BLE，第二条回读路由和串口配置。

```json
{"method":"config.set","params":{"id":72,"version":"1.0","cmd":"config.set","args":{"patch":{"data_route_uart1":2,"data_route_ble":1,"data_route_mqtt":2}}}}
```

```json
{"method":"config.get","params":{"id":"read-73","version":"1.0","cmd":"config.get","args":{"domains":["datapipe","uart"]}}}
```

单独改路由无需重启。检查 `data.datapipe.saved` 和 `effective`，同时核对回环覆盖及独占状态。与原生 v1 一样，应为同一 MQTT 通道的相邻请求留出至少 200 ms。

**UART1 示例**。暂停工业通信后设置 19200 8N1。实际改参成功会安排设备重启。重连后用新请求查询驱动状态，并用 config.get 核对保存值。

```json
{"method":"config.set","params":{"id":"uart-74","version":"1.0","cmd":"config.set","args":{"patch":{"uart_baudrate":19200,"uart_data_bits":8,"uart_stop_bits":1,"uart_parity_mode":"none"}}}}
```

```json
{"method":"uart.runtime","params":{"id":75,"version":"1.0","cmd":"uart.runtime","args":{}}}
```

返回 `effect=reboot` 表示保存后需重启。写请求超时可能已生效，先核对实际状态，再决定是否需要操作。试验结束后按原始快照恢复。方法与内部命令冲突时返回 `invalid_argument`，不执行配置写入。旧式裸 `method/params` 不支持。

## 3. 认证

- `auth.login` 参数：`{"username","password"}`。
- 成功：`data.token`、`data.expires_in`（600s）。
- token 放请求顶层；连接断开即失效，重连必须重新登录。
- `auth.admin.set` 成功后会作废所有既有 token；客户端必须丢弃本地 token 并重新 `auth.login`。
- `device.info` 无 token、无副作用，可用于版本/安全能力探测。

## 4. 命令目录

### 4.1 设备/状态

| cmd | args | 说明 |
| --- | --- | --- |
| `device.info` | `{}` | 型号、固件、device_id、`protocol_versions:["1.0"]`、`build_variant`、security |
| `device.status` | `{}` | 运行时长、复位原因、堆、BLE/MQTT、分区、网络摘要 |
| `gpio.status` | `{}` | relay/led/input、io_seq、极性、上电策略、引脚 |
| `uart.runtime` | `{}` | UART 保存值、驱动值 `active`、引脚及收发计数 |
| `config.get` | `{"domains"?:["network","mqtt","bluetooth","uart","gpio","web","datapipe","cloud"]}` | 脱敏配置，cloud 仅登录后 BLE 显式读取 |
| `io.get` | `{}` | IO + 网络摘要（旧 getStatus 语义） |

### 4.2 配置

| cmd | args | 说明 |
| --- | --- | --- |
| `config.set` | `{"patch":{...},"if_instance"?:string,"if_revision"?:object}` | 同步 patch；BLE v1 允许 network/static 域；MQTT 仍禁止 net/MQTT 域 |

- BLE v1 静态 IP：`patch` 内 `sta_use_static`/`sta_static_ip`/gateway/netmask/dns1/dns2；`effect:"reboot"` 时响应后重启。
- `network`/`mqtt`/`bluetooth`/`uart`/`web` 域按 `config_apply` 校验。旧式无条件写忽略未知字段，MQTT 条件写拒绝未知字段。
- MQTT v1 `config.set` 可改 UART、路由和 GPIO。混入网络、MQTT、蓝牙或管理员认证域时整次返回 `forbidden`。

#### M1-12 · MQTT 条件保存

登录 BLE 后从同一份 `config.get` 读取 `data.config_instance` 和 `data.mqtt.revision`。保存时将 `if_instance`、`if_revision.mqtt` 放在 args 中，与 patch 同级。冲突返回 `config_conflict`，需重读后人工确认。旧客户端仍可无条件写入。示例、回退和权限见 [M1-12](M1-12.md)。

#### M1-04 · 物联随控云端绑定

登录 BLE 后，可在同一次 config.get 中显式请求 mqtt 和 cloud。只读取 cloud 的独立示例如下。

```json
{"id":"bind-1","version":"1.0","cmd":"config.get","args":{"domains":["cloud"]}}
```

```json
{"id":"bind-1","ok":true,"data":{"cloud":{"provider":"thingsboard","configured":true,"test_binding":false,"device_token_binding":true,"sync_state":"synced","device_uuid":"11111111-1111-4111-8111-111111111111","api_host":"192.0.2.27","api_port":8100,"api_tls":false,"device_name":"Example","binding_version":1}}}
```

无可用缓存时返回 provider、configured=false、test_binding、device_token_binding 和 sync_state。云端配置可离线读取，实际连接状态取同次请求的 mqtt.connected。开发版小程序只自动导入 IPv4 和 api_tls=false 的 Web 入口。测试版可在蓝牙登录后调用独立命令领取临时授权。设备列表中已确认的绑定不会被自动替换。

省略 domains 不增加 cloud。MQTT 来源请求 cloud 时整条查询返回 invalid_argument，message 为 domain_not_supported。此域没有 config.set 写入口。旧固件也会拒绝未知域，开发版只有在收到该明确信号后才改读 mqtt，保留手填。其余错误沿用现有登录、超时和断链处理。

#### M1-05 · 蓝牙登录后的测试授权

测试镜像显式开启 CONFIG_APP_TB_TEST_BINDING 后，已登录的 BLE 会话可发送 `cloud.bind`，args 为 {}。默认构建不注册该命令。普通查询永不返回 Key。断开时淘汰旧连接的 CMD 响应，分片提交前校验会话。

响应 data.state 为 change_password 时，用户可用 auth.admin.set 修改管理员密码，随后重新登录。offline、no_binding、no_grant 分别表示未连接、缺少公开属性和缺少可用授权。只有 ready 携带 device_uuid、api_host、api_port、binding_version、expires_at（Unix 秒）和 api_key。手机核对目标、版本和有效期，再从云端验证实体与 IO。ready 本身不证明 Key 有效，也不代表首任所有权。

测试平台在原六项共享属性外增加 app_api_key 字符串，按 UUID|IPv4|端口|版本|十位到期秒|客户Key 编码。仅用于隔离测试，平台可读，HTTP 与未加密 MQTT 有明文暴露风险。限单设备临时客户，平台另设到期并负责撤销。固件只在 RAM 保留授权，刷新、断线或来源切换即清除。手机检查时间，固件不依赖实时时钟。

#### M1-11 · 通过蓝牙绑定设备 Access Token

显式启用 `CONFIG_APP_TB_DEVICE_BINDING=y` 后，cloud 域返回 `device_token_binding=true`。已登录的 BLE 管理员调用 `cloud.bind_device`，args 为 {}，超时 6500 ms。默认关闭，独立于临时用户授权开关，MQTT 禁止调用。命令只读，设备登录令牌与设备 Access Token 各自独立。

仅 ready 返回 device_uuid、api_host、api_port、binding_version、device_token。非 ready 仅返回 state。offline 表示未联网，no_binding 表示本次连接尚无可用的公开 HTTP 绑定，change_password 要求先更换出厂密码再重新登录，no_token 表示缺少设备凭据。旧 app_api_key 的 invalid_grant 不影响有效的公开绑定。手机核对目标、版本、device.info 与 io.get，全部通过再记住设备凭据。无需发布 app_api_key，不经 config.get 回显 Token。

开发测试仅限可信手机和隔离环境，BLE 和 HTTP 均有明文暴露风险。禁记原始回包、请求 URL、凭据。回退时关闭该选项并重新构建。旧客户端仍用独立的 M1-05 命令，已记住的设备凭据不会因关闭功能而撤销。

### 4.3 IO / UART / 数据面

| cmd | args |
| --- | --- |
| `led.set` / `led.toggle` | `{"value":bool}` / `{}` |
| `relay.set` / `relay.toggle` | `{"value":bool}` / `{}` |
| `io.set` | `{"relay_on"?:bool,"led_on"?:bool}` |
| `uart.send` | `{"encoding":"text"/"hex","data":"..."}`（仅 BLE） |
| `data.loopback` | `{"enabled":bool}`（仅 BLE） |

#### 外部 MCU 指令交互（MCU-01）

已登录 BLE CMD 与已认证的 MQTT RPC 可调用 `uart2.status` 和 `uart2.exchange`。UART2 与 UART1 数据面独立，不转发原始 JSON。见 [接口、短帧与错误处理](MCU-01_UART2.md)。

#### 上位机配置 UART1 串口参数（DP-04）

BLE CMD 和 MQTT RPC 共用以下 v1 请求。先保存原参数，暂停工业数据转发业务，再提交需要修改的字段。设备重启期间通信会中断。

```json
{"id":40,"version":"1.0","cmd":"config.get","args":{"domains":["uart"]}}
```

从 `data.uart` 读取保存值。`uart_rx_gpio` 和 `uart_tx_gpio` 只读。下表四个字段均可单独修改，省略的字段保持原值。整数也可用纯十进制数字串。

| 字段 | 可写值 | 回读示例 |
|---|---|---|
| `uart_baudrate` | 1 到 4000000 的整数，实际速率受硬件分频影响 | `9600` |
| `uart_data_bits` | 5、6、7、8 | `8` |
| `uart_parity_mode` | `none`、`even`、`odd`，也接受对应的 0、2、3 | `"even"` |
| `uart_stop_bits` | 1、2 | `1` |

例如，设置为 9600 8E1。

```json
{"id":41,"version":"1.0","cmd":"config.set","args":{"patch":{"uart_baudrate":9600,"uart_data_bits":8,"uart_stop_bits":1,"uart_parity_mode":"even"}}}
```

- **有变化**。保存成功后，`data.effect="reboot"`、`saved=true`、`applied=false`、`restart_required=true`。设备先尝试回复，再安排约 1.5 秒后整机重启。并发更新共享重启任务，以启动时最后保存的配置为准。回复送达和 MQTT PUBACK 均无保证。
- **无变化**。仅提交与保存值相同的串口参数时，`effect="none"`、`saved=true`、`applied=true`、`restart_required=false`。不会重复写盘或另排重启。这组标志仅描述本次提交。
- **混合提交**。路由遵循 DP-03 的生效时序，串口保持原参数直至重启。若需协调切换，先改串口，重连核对后再开通新路由。
- **失败**。串口参数非法返回 `invalid_argument`，配置事务占用返回 `busy`，存储失败返回 `storage_failed`。以上失败不提交部分字段，也不为本次请求安排重启。

重连后再次读取 `config.get` 的 `uart` 域，并查询驱动。超时或断链时先回读，不自动重发写请求。

```json
{"id":42,"version":"1.0","cmd":"uart.runtime","args":{}}
```

`data` 顶层的 `baudrate`、`data_bits`、`stop_bits`、`parity`、`frame` 仍为保存值。`data.active` 使用相同字段描述驱动读数，示例如下。

```json
{"baudrate":9600,"data_bits":8,"stop_bits":1,"parity":2,"frame":"8E1"}
```

实际波特率可能略有偏差。驱动未安装、状态不可用或读取失败时 `active=null`，应检查 `runtime_available`、`driver_installed` 和 `last_apply_error`，不能据保存值判定配置已生效。

当 `runtime_available=true` 时，BLE 和 MQTT 的 `uart.runtime` 返回同一组驱动统计。两个序号从本次启动的 0 开始，按无符号 32 位回绕。上位机应在同一启动段比较增量，旧固件可能始终返回 `rx_sequence=0`。

- 每次驱动读出至少 1 B，`rx_sequence` 增加 1。合并短读前就计数，后续因路由切换或队列已满而丢弃的字节也已计入。空轮询和读取失败不计。
- 每次驱动接受至少 1 B，`tx_sequence` 增加 1。数据转发与 BLE `uart.send` 共用序号。短写按一次计算，`last_bytes_sent` 记录实际接受长度，`last_tx_preview` 仅预览已接受的前缀。`last_send_at_ms` 是该次写入时的启动后毫秒数，`last_tx_encoding` 记录编码。拒绝、失败或零写入均保留上次记录。
- 例如 600 B 分三次读入时，接收序号增加 3。序号用于判断驱动活动，无法直接推算字节数、工业帧数或对端是否收齐。需要验证完整性时按接收端实际字节比对。

**兼容与回退**。沿用 v1 外壳和原存储结构，旧配置无需迁移。旧固件可能拒绝改参，缺少 `active` 的响应无法验证驱动。升级后旧客户端发送含 UART 差异的全量配置可能触发重启，建议只提交用户改动。回退时写回原四项，待重启后核对保存值和驱动值，再恢复业务。

#### 上位机可配置的三通道数据路由（DP-03）

BLE CMD 与 MQTT RPC 都可通过 `config.set` 设置路由。每行是一个来源，目的端 UART1、BLE、MQTT 的位值分别为 1、2、4，多个目的按位或。每项使用 0 到 7 的整数，0 关闭该来源的转发。六个跨端方向可独立勾选，已有自路由位保持兼容。原始数据不进入命令解析器。

| 上位机示例 | `data_route_uart1` | `data_route_ble` | `data_route_mqtt` |
|---|---:|---:|---:|
| 原默认值 | 2 | 5 | 2 |
| BLE 与 UART1 双向 | 2 | 1 | 0 |
| MQTT 与 UART1 双向 | 4 | 0 | 1 |
| UART1 同时上报两端 | 6 | 0 | 0 |
| 三路双向 | 6 | 5 | 3 |
| 关闭数据转发，保留管理 | 0 | 0 | 0 |

例如将串口上行同时送到 BLE 和 MQTT，只接收 MQTT 下行。以下示例省略传输层认证信息。

```json
{"id":31,"version":"1.0","cmd":"config.set","args":{"patch":{"data_route_uart1":6,"data_route_ble":0,"data_route_mqtt":1}}}
```

用同一个 patch 提交要一起切换的字段，未提交项保持原值。校验失败或保存失败保留原配置。仅更改路由无需重启。配置成功后通过以下请求核对，省略 `domains` 时不增加响应字段。

```json
{"id":32,"version":"1.0","cmd":"config.get","args":{"domains":["datapipe"]}}
```

```json
{"id":32,"ok":true,"data":{"datapipe":{"saved":{"data_route_uart1":6,"data_route_ble":0,"data_route_mqtt":1},"effective":{"data_route_uart1":6,"data_route_ble":0,"data_route_mqtt":1},"loopback":false,"mqtt_exclusive":true}}}
```

- **独占**。保存值满足 `(data_route_mqtt & 1) != 0` 且 `(data_route_ble & 1) == 0` 时，`mqtt_exclusive` 为真。BLE 的 `uart.send` 被拒绝，`error.code` 为 `guard_rejected`。这条规则在回环期间同样有效。MQTT 仍不能调用 `uart.send`。
- **兼容与回退**。已有位图无需迁移。使用上述独占组合且依赖 BLE 直写的旧客户端会受影响。需要恢复 BLE 直写时，先确认允许混合写入，再将 `data_route_ble` 的 UART1 位置 1，或取消 MQTT 到 UART1 的转发。两路均未选中时保留 BLE 命令直写能力。混合写入不保证工业帧互斥。
- **回环**。仅 BLE 可临时启用。三路有效值为 1、2、4，各自回送。回环中更新路由只改变 `saved` 和独占判定。关闭或 BLE 断开后 `effective` 恢复到最新 `saved`，旧会话不能重新开启回环。
- **切换**。有效位图变更只使相应来源积压的旧数据失效，包括复制中的块和跨切换的 MQTT 分片。已交给驱动或发送缓冲的字节不撤回。上位机需在工业帧边界切换，不能把配置成功视为对端收包确认。

### 4.4 网络

| cmd | args | 说明 |
| --- | --- | --- |
| `network.status` | `{}` | STA/IP/MQTT/trial 摘要 |
| `network.scan` | `{}` | 同步扫描；BLE 可用，MQTT 禁止 |
| `network.profile.list` | `{}` | 已登录 BLE。返回布尔 `supports_tryconnect`、`supports_wifi_only` 和 `profiles`，每条只含 `ssid` 与布尔 `password_set` |
| `network.profile.tryconnect` | `{"ssid":"Yard","idempotency_key":"wifi-example-001"}` | 已登录 BLE。用板内记录发起异步试连，返回 `operation_id` 和 `state` |
| `network.profile.delete` | `{"ssid"}` | 普通删除；最后一个 profile 返回 `last_profile`；仅 BLE |
| `network.reconnect` | `{}` | 用当前正式配置重连；仅 BLE |
| `network.tryconnect` | `{"ssid","password"?,"idempotency_key"?,"ip_mode"?,"wifi_only"?}` | 异步；返回 `operation_id`、`state:"accepted"` |
| `operation.get` | `{"operation_id"}` | 查询状态；BLE 可查全部 operation，MQTT 仅可查 MQTT-owned。当前 v1 命令入口只有 BLE/MQTT；源码保留的 HTTP owner 枚举不代表 HTTP 命令通道仍存在 |
| `network.apply` | `{"operation_id"}` | 提交 GOT_IP 事务；owner 必须匹配 |
| `network.cancel` | `{"operation_id"}` | 取消事务；BLE 可跨 owner，MQTT 只能取消 MQTT-owned |

普通 `network.tryconnect` 的 `ip_mode`：`"keep"`（默认）或 `"dhcp"`；`"static"`、`allow_leave_static` 返回 `invalid_argument`。当前静态模式下跨 SSID 或 `ip_mode="dhcp"` 返回 `static_ip_pinned`；离开静态需先 BLE v1 `config.set` 切 DHCP。

### 4.5 身份/维护

| cmd | args | 来源 |
| --- | --- | --- |
| `auth.login` | `{"username","password"}` | BLE |
| `cloud.bind_device` | `{}` | 已启用固定 Token 绑定的 BLE 管理员，须已更改出厂密码 |
| `cloud.bind` | `{}` | 仅启用测试开关的已登录 BLE |
| `auth.admin.set` | `{"old_password","new_password","new_username"?}` | BLE |
| `provisioning.pin.set` | `{"pin","password"}` | BLE |

## 5. 网络事务

```text
network.tryconnect / network.profile.tryconnect
  -> data.operation_id / state=accepted
  -> operation.get 轮询到 got_ip（或 failed/cancelled/expired）
  -> network.apply({operation_id}) 或 network.cancel({operation_id})
```

### WIFI-02 仅验证 Wi-Fi

先登录 BLE 并读取能力。仅在 `supports_wifi_only === true` 并且用户选择只验证 Wi-Fi 时，在任一试连的 `args` 内附加布尔 `wifi_only:true`。新输入网络须显式带 `password`，开放网络传空串。板内记录还要求 `supports_tryconnect === true`，禁止带密码。服务不可达仍可在目标网络关联和地址验证成功后显式提交。试连结果、断开原因、重试时间和 ThingsBoard 字段见 [WIFI-02 小程序对接](WIFI-02.md)。

### 使用设备内已保存的网络

1. 登录后请求 `network.profile.list`。仅当 `data.supports_tryconnect === true` 时提供板内试连。旧固件没有该能力位，旧客户端仍可忽略新增字段。回退固件后重新读取列表，不需要迁移 NVS。
2. `network.profile.tryconnect` 的 `args` 需要两个必填字符串，另可选布尔 `wifi_only`。SSID 按 UTF-8 字节精确匹配（1–32 字节），保留大小写与首尾空格。请求键为 1–64 字节，复用同一 BLE 任务的键可查回任务编号和当前状态。不同意图或改用普通试连时换新键。禁止传入 `password`（包括空值）、`ip_mode` 或其他参数。
3. 查询板内记录失败时，缺失返回 `not_found`，存储读取异常返回 `storage_failed`。不使用空口令重试。已保存且口令为空的记录可以试连开放网络。静态 IP 跨 SSID 仍返回 `static_ip_pinned`。其他任务占用时返回 `busy`。
4. 首次受理返回 `{"operation_id":"op-001","state":"accepted"}`（编号示例）。小程序等待受理响应 20 秒，每 500 毫秒查询 `operation.get`。约 60 秒为客户端观察窗口，不改变设备 TTL。用户取消或超过观察窗口时按任务号调用 `network.cancel`。异步错误如 `wrong_password`、`ap_not_found` 从任务状态读取。
5. 受理和 `got_ip` 均不修改主网。省略 `wifi_only` 或传布尔 false 时按原规则验证已配置的目标。只有 `network.apply` 提交已验证的候选时才持久化主网与列表。板内开放网络在此步骤清除上一主网密码。新输入网络显式启用仅验证 Wi-Fi 且验证为空口令时也清除旧口令。旧请求和 `config.set` 的空串语义不变。
6. 提交后分别回读 `config.get` 的 network 域、`network.status` 及列表。用 `sta_ssid` 判断已保存主网，用 `connected_ssid` 判断实际网络，分别展示 IP、联网验证与 MQTT 状态。更新口令仍用普通试连，提交会将目标设为主网。主网重连使用 `network.reconnect`。

### 两种试连的共有规则

- 不再有 v0 同步 `trial_id` 协议。
- `apply` 成功返回 `state:"success"`、`saved:true`、`applied:true`。
- 失败/取消后事务进入终态；终态保留 600s，可用 `operation.get` 查询。
- `operation.get` 的 `cleanup_state` 为 P1 独立资源清理诊断字段，取值 `none|running|ok|fail`。`state` 才是 operation 生命周期终态的唯一判断依据；`cleanup_state=running` 不得覆盖或否定终态，且终态下仍可能为 `running`（P1 200ms 兼容行为）。客户端可继续查询 `operation.get` 观察该字段变化，但不得把 `running` 作为永久轮询条件，也不得把 `ok` 当作 Wi-Fi 持久配置恢复完成。网络实际状态仍以 `network.status`、`config.get` 等接口为准。
- 静态 IP 模式跨 SSID 被拒绝；`network.apply` 不再无条件把静态改 DHCP。

## 6. 错误码

常用 v1 code：

`invalid_argument`、`unauthorized`、`forbidden`、`busy`、`not_found`、`operation_state`、`trial_invalid`、`wrong_password`、`ap_not_found`、`wifi_scan_failed`、`connect_timeout`、`connect_failed`、`wifi_config_offline`、`static_ip_pinned`、`last_profile`、`storage_failed`、`rollback_failed`、`apply_failed`、`rate_limited`、`internal_error`。

规则：

- 参数/字段问题 → `invalid_argument`
- 未认证/过期 token → `unauthorized`
- source/权限/生产关闭 → `forbidden`
- 事务忙 → `busy`
- 事务状态不符 → `operation_state`
- 静态 IP 锁定 → `static_ip_pinned`
- 最后一个 profile 删除 → `last_profile`

## 7. v1-only 兼容

- 无 `version` 的 v0 请求返回 `unsupported_version`；不自动降级。
- `device.info.protocol_versions` 只返回 `["1.0"]`。
- 旧固件不支持 v1；小程序如需兼容旧设备，必须先探测再选择方言；新固件只走 v1。
- 速率限制：每 transport 约 5 次/秒（200ms）；超限 `rate_limited`。

## 8. 当前限制

- `operation.event` 未实现，必须轮询 `operation.get`。
- `network.validate`、`config.validate`、`system.reboot`、`factory.reset` 未实现。
- `network.scan` 仍同步。
- `network.apply` 内部仍复用旧提交实现，但对外只暴露 `operation_id`。
- MQTT v1 命令需要原始 v1 payload；TB 服务端不需要协议改造，只负责透传。
- BLE v1 静态 IP 写入/恢复、`network.apply` 成功路径已在 C8E4 自测通过；MQTT v1 原始注入仍未验证。
