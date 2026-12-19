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
| `uart.runtime` | `{}` | UART 帧/波特率/引脚/驱动/收发计数 |
| `config.get` | `{"domains"?:["network","mqtt","bluetooth","uart","gpio","web","datapipe"]}` | 脱敏配置 |
| `io.get` | `{}` | IO + 网络摘要（旧 getStatus 语义） |

### 4.2 配置

| cmd | args | 说明 |
| --- | --- | --- |
| `config.set` | `{"patch":{...},"idempotency_key"?}` | 同步 patch；BLE v1 允许 network/static 域；MQTT 仍禁止 net/MQTT 域 |

- BLE v1 静态 IP：`patch` 内 `sta_use_static`/`sta_static_ip`/gateway/netmask/dns1/dns2；`effect:"reboot"` 时响应后重启。
- `network`/`mqtt`/`bluetooth`/`uart`/`web` 域按 `config_apply` 校验；未知字段忽略。
- MQTT v1 `config.set` 仅允许非 net/MQTT/BT/UART/admin 域。

### 4.3 IO / UART / 数据面

| cmd | args |
| --- | --- |
| `led.set` / `led.toggle` | `{"value":bool}` / `{}` |
| `relay.set` / `relay.toggle` | `{"value":bool}` / `{}` |
| `io.set` | `{"relay_on"?:bool,"led_on"?:bool}` |
| `uart.send` | `{"encoding":"text"/"hex","data":"..."}`（仅 BLE） |
| `data.loopback` | `{"enabled":bool}`（仅 BLE） |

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
| `network.profile.list` | `{}` | SSID + `password_set`；仅 BLE |
| `network.profile.delete` | `{"ssid"}` | 普通删除；最后一个 profile 返回 `last_profile`；仅 BLE |
| `network.reconnect` | `{}` | 用当前正式配置重连；仅 BLE |
| `network.tryconnect` | `{"ssid","password"?,"idempotency_key"?,"ip_mode"?}` | 异步；返回 `operation_id`、`state:"accepted"` |
| `operation.get` | `{"operation_id"}` | 查询状态；BLE 可查全部 operation，MQTT 仅可查 MQTT-owned。当前 v1 命令入口只有 BLE/MQTT；源码保留的 HTTP owner 枚举不代表 HTTP 命令通道仍存在 |
| `network.apply` | `{"operation_id"}` | 提交 GOT_IP 事务；owner 必须匹配 |
| `network.cancel` | `{"operation_id"}` | 取消事务；BLE 可跨 owner，MQTT 只能取消 MQTT-owned |

`ip_mode`：`"keep"`（默认）或 `"dhcp"`；`"static"`、`allow_leave_static` 返回 `invalid_argument`。当前静态模式下跨 SSID 或 `ip_mode="dhcp"` 返回 `static_ip_pinned`；离开静态需先 BLE v1 `config.set` 切 DHCP。

### 4.5 身份/维护

| cmd | args | 来源 |
| --- | --- | --- |
| `auth.login` | `{"username","password"}` | BLE |
| `auth.admin.set` | `{"old_password","new_password","new_username"?}` | BLE |
| `provisioning.pin.set` | `{"pin","password"}` | BLE |

## 5. 网络事务

```text
network.tryconnect
  -> data.operation_id / state=accepted
  -> operation.get 轮询到 got_ip（或 failed/cancelled/expired）
  -> network.apply({operation_id}) 或 network.cancel({operation_id})
```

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
