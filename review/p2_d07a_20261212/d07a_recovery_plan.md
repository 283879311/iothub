# D-07-A 设备配置恢复方案（纯 Host 准备）

> 状态：D07_A_DOCUMENT = READY_FOR_REVIEW
> 范围：只编写恢复方案；不读取设备配置、不执行恢复演练、不写配置。
> 本文件不是恢复授权。设备、串口 OPEN、BLE 连接、配置写入、重启、
> 网络重连和 OTA 均需另行授权。

## 0. 结论与边界

```text
D07_A_SCOPE       = READY_FOR_REVIEW
D07_A_DOCUMENT    = READY_FOR_REVIEW
D07_A_HOST_ONLY   = PASS（仅本机文档编写）
DEVICE_TOUCH      = NONE
SERIAL_OPEN       = NONE
BLE_CONNECT       = NONE
CONFIG_READ       = NONE
CONFIG_WRITE      = NONE
RESTORE_EXERCISE  = NOT_RUN
```

D-07-A 只回答“恢复前要记录什么、允许恢复什么、按什么顺序核验、何时停止”。
它不证明任何设备已经恢复，也不把 `config.set` 成功当作恢复 PASS。

## 1. 恢复前基线

### 1.1 必须记录的身份与固件字段

执行任何恢复前，授权记录和证据中必须包含：

| 项目 | 来源 | 要求 |
|---|---|---|
| `device_id` | `device.info` | 与本次授权目标一致；不以 `/dev/ttyUSBx` 推断 |
| `model` | `device.info` | 与目标产品一致 |
| `firmware` | `device.info` | 记录完整值 |
| `build_sha` | `device.info` | 记录完整值，不能只记短前缀 |
| `build_variant` | `device.info` | 记录生产/测试变体 |
| `protocol_versions` | `device.info` | 必须包含 `1.0` |
| 配置 schema 基线 | 当前固件源码/文档 | 当前为 `APP_CONFIG_VERSION=11`；不是 wire 字段，需与 build 绑定记录 |
| 授权记录 | 本次 D-07-B 授权 | 设备身份、允许字段、发送次数、恢复目标、停止条件 |

`device.info` 和 `config.get` 的原始响应必须保存；不得用手工摘要替代原始证据。

### 1.2 配置基线内容

在单独授权的只读阶段，至少记录：

```text
device.info
config.get   domains=["network","mqtt"]
network.status
device.status
```

`config.get` 的 `network`/`mqtt` 域需保存完整 JSON，至少包括：

```text
network.net_mode
network.sta_ssid
network.sta_password_set
network.sta_use_static
network.sta_static_ip
network.sta_static_gateway
network.sta_static_netmask
network.sta_static_dns1
network.sta_static_dns2

mqtt.mqtt_backend
mqtt.mqtt_host
mqtt.mqtt_port
mqtt.mqtt_use_tls
mqtt.mqtt_token_set
```

口令和 token 的**明文不在基线中出现**；只记录 `*_set` 布尔值。若恢复需要原口令，
只能使用本次授权指定的仓库外凭据来源，并在证据中记录“已配置/未配置”，不记录值。

### 1.3 证据文件

每次恢复前建立独立 run directory，至少包含：

```text
authorization.md          本次授权范围、字段、次数、停止条件
device_info.json          device.info 原始响应
config_before.json        config.get 原始响应（含脱敏字段）
network_before.json       network.status 原始响应
device_status_before.json device.status 原始响应
serial.log                单读者串口日志（如本次授权允许）
ble_frames.log            BLE 请求/响应原始帧（如本次授权允许）
restore_patch.json        计划写回的 patch（秘密字段不落盘明文）
hashes.txt                上述文件 SHA256
```

所有文件必须记录采集时间、设备身份、build_sha、命令和响应 ID。证据不完整时，
恢复流程不得进入写入阶段。

### 1.4 基线停止条件

出现以下任一情况立即停止，不写配置、不重试、不换端口：

- `device_id`、`model`、`firmware`、`build_sha` 与授权不一致；
- 发现多个候选设备、端口映射不唯一，或 `/dev/ttyUSBx` 与 by-id 不一致；
- `device.info` / `config.get` 超时、分片不完整、JSON 无法重组；
- `config.get` 缺少本方案要求的字段，或出现未知字段；
- 基线文件缺失、哈希不一致、时间线无法对齐；
- 采集期间设备复位、断连、重启或配置发生变化；
- 任何口令/token 明文进入日志、终端、截图或证据文件。

## 2. 允许恢复的字段

### 2.1 内容级允许集合

只有本次授权明确列出、且基线中确有记录的字段可以恢复。默认候选集合如下；
实际执行以该次授权清单为准，不在清单中的字段一律禁止。

| 字段 | 类型 | 取值约束 | 固件生效方式 | 恢复内容允许 |
|---|---|---|---|---|
| `net_mode` | string | 只能是 `sta` | reboot | 仅当原值为 `sta` |
| `sta_ssid` | string | 1–32 字节，保留原值 | reboot | 仅当原值非空且本次改过 |
| `sta_password` | string | 8–64 字节；不得写日志 | reboot | 仅当原值已设置且本次改过，且有仓库外凭据来源 |
| `sta_use_static` | bool | 原值 | reboot | 仅当本次测试改过 |
| `sta_static_ip` | string | 合法 IPv4，非 `0.0.0.0` | reboot | 仅当原值非空、原配置为静态且本次改过 |
| `sta_static_gateway` | string | 合法 IPv4，非 `0.0.0.0` | reboot | 同上 |
| `sta_static_netmask` | string | 合法 IPv4 | reboot | 同上 |
| `sta_static_dns1` | string | 合法 IPv4 或空 | reboot | 仅当原值非空且本次改过 |
| `sta_static_dns2` | string | 合法 IPv4 或空 | reboot | 仅当原值非空且本次改过 |
| `mqtt_backend` | string | 原值，≤15 字节 | subsys | 仅当原值非空且本次改过 |
| `mqtt_host` | string | 原值，≤63 字节 | subsys | 仅当原值非空且本次改过 |
| `mqtt_port` | number | 1–65535 | subsys | 仅当原值有效且本次改过 |
| `mqtt_use_tls` | bool | 原值 | subsys | 仅当本次测试改过 |

#### 2.1.1 基线为空或未设置时的不可恢复项

以下情况不能靠“写回原值”恢复，必须在测试授权阶段排除，或另行授权专门的清除/
恢复方法：

| 基线状态 | 测试写入 | 为什么不能普通恢复 |
|---|---|---|
| `sta_password_set=false` | 新增口令 | 恢复为空需要 `sta_password_clear`，本方案禁止 |
| `sta_ssid` 为空 | 写入 SSID | 恢复为空需要 `sta_ssid_clear`，本方案禁止 |
| static 字段为空 | 写入静态值 | `config.set` 空串是 `empty_keeps`，不会清空 |
| `mqtt_backend`/`mqtt_host` 为空 | 写入非空值 | `empty_keeps` 不会恢复为空 |
| `mqtt_port=0` | 写入端口 | 0 不是合法恢复值 |

因此，测试授权必须先核对基线：若基线为空/未设置，不得把对应字段纳入可写范围，
除非该次授权同时定义了独立的清除路径、允许字段和恢复验证。


`mqtt_token` 默认**不在允许集合**：token 是敏感凭据，恢复 token 需要单独授权和
仓库外秘密来源；不得把 token 写入 `restore_patch.json` 或任何日志。

### 2.2 明确禁止

禁止修改或触发：

```text
sta_password_clear / sta_ssid_clear / token_clear / mqtt_token
ap_ssid / ap_password / startup_fallback_to_ap
bt_role / bt_device_name
uart_baudrate / uart_data_bits / uart_stop_bits / uart_parity_mode
relay_power_policy / led_power_policy / relay_active_high / led_active_high
input_active_low
data_route_uart1 / data_route_ble / data_route_mqtt
auth_username / auth_pass_salt / auth_pass_hash
provisioning pin / web/admin 配置
network.profile.delete / factory reset
OTA / 固件写入 / 分区擦除
```

### 2.3 生效方式闸门

即使字段在允许集合内，也不等于允许立即执行：

- `network`/static 字段的固件生效方式是 **reboot**；
- `mqtt` 字段的生效方式是 **subsys**（MQTT 重连）；
- 本方案不授权重启、网络重连或 OTA；
- 若恢复 patch 的预期 `effect` 为 `reboot` 或 `subsys`，必须在执行前停下，
  由该次设备授权明确允许该副作用、重启后的重连/重新登录步骤和停止条件；
- 不得为了“让配置生效”自行调用 `network.reconnect`、重启命令或重新配网。

## 3. 恢复步骤

### Step 0：授权与身份前置检查

**输入**：本次 D-07-B 授权、目标设备身份、固件基线。
**预期**：设备身份、build_sha、允许字段、发送次数、停止条件全部明确。
**停止条件**：任一不一致；授权未明确允许串口 OPEN、BLE 连接或写入。

### Step 1：只读基线采集

**输入**：已授权的只读通道。
**预期**：`device.info`、`config.get`、`network.status`、`device.status` 完整；
原始帧可重组；文件哈希生成。
**停止条件**：基线缺失、超时、分片不完整、身份/配置变化、出现秘密明文。

### Step 2：离线生成 restore patch

**输入**：`config_before.json`、本次修改记录。
**预期**：patch 只包含实际改过且允许恢复的字段；值与基线一致；字段类型/长度
通过本地校验；patch 哈希记录；秘密字段不写入明文。
**停止条件**：出现未授权字段、基线缺字段、值无法确认、patch 校验失败。

### Step 3：执行恢复写入

**输入**：单独授权的设备写通道、单次发送许可、Step 2 patch。
**预期**：只发送一次；记录请求/响应原始帧、`changed`、`effect`。
**停止条件**：

- 响应超时、断链、`ok=false`、`changed` 与预期不符；
- `effect` 为 `reboot`/`subsys` 但该副作用未获授权；
- 设备重启、掉线或身份变化。

写请求结果不确定时**不得盲目重发**；设备可能已经执行。记录为
`RESTORE_UNKNOWN`，停止后续步骤并保留证据。

### Step 4：恢复后核对

**输入**：Step 3 结果、同一设备身份。
**预期**：重新只读获取 `config.get`、`network.status`、`device.status`；
配置内容与基线一致；运行态恢复；业务连通性恢复。
**停止条件**：任一核对失败、读回超时、配置内容不一致、设备未回到基线运行态。

### Step 5：失败处理

- 不重试、不重启、不切换恢复路径；
- 保存当前证据和失败时间线；
- 标记 `RESTORE_FAILED` 或 `RESTORE_UNKNOWN`；
- 等待人工/另行授权处置。

### Step 6：收尾

- 计算证据文件 SHA256；
- 更新任务台账和恢复记录；
- 恢复长期在线观察（如适用）；
- 不把“写入成功”改写成“恢复成功”。

## 4. 验证标准

恢复 PASS 必须同时满足以下三类，缺一不可。

### 4.1 配置内容一致

- `config.get` 的允许字段逐项等于基线；
- 口令/token 只比较 `*_set` 布尔值，不读取或打印明文；
- 无未授权字段被改动；
- 字段类型、长度、IPv4 格式符合约束。

### 4.2 设备运行态恢复

至少核对：

```text
network.status.sta_connected
network.status.sta_has_ip
network.status.sta_ip
network.status.connected_ssid
network.status.internet_verified
network.status.mqtt_connected
device.status 同一窗口的对应字段
```

`sta_connected=true` 不等于正式配置的 AP 已连接；必须同时看 `connected_ssid`
与 `sta_ip`/`mqtt_connected`，并按 Contract 解释 `got_ip`、`internet_verified`。

### 4.3 业务连通性

- MQTT 会话恢复，broker 端点与基线一致；
- 在明确时间窗内收到新的 telemetry/attributes 或完成一次受控请求；
- 不使用旧值、缓存值或历史在线状态冒充恢复后连通；
- 业务验证失败时，即使配置内容一致，也不得判恢复 PASS。

### 4.4 判定

```text
写入成功但未读回                    -> NOT_PASS / RESTORE_UNKNOWN
配置一致但运行态未恢复              -> FAIL
配置与运行态一致但业务不通          -> FAIL
三类全部通过                        -> RESTORE_PASS
```

恢复 PASS 只对本次设备、本次 build_sha、本次基线和本次授权有效，不外推到
其他设备、其他固件或其他网络环境。

## 5. 授权边界

- 本文件通过审查不等于允许实际恢复；
- 串口 OPEN 会触发设备复位，不能包含在普通 USB 枚举授权中；
- BLE 连接、`device.info`、`config.get`、`network.status` 均需单独设备只读授权；
- `config.set`、配置写入、重启、网络重连、恢复演练均需单独写操作授权；
- OTA、固件写入、分区擦除不在 D-07-A 范围；
- 真实口令/token 不写入源码、文档、日志、终端、截图或 Git；
- 本轮不构建、不烧录、不执行 Git。

## 6. 当前状态

```text
D07_A_SCOPE       = READY_FOR_REVIEW
D07_A_DOCUMENT    = READY_FOR_REVIEW
D07_A_HOST_ONLY   = PASS
DEVICE_TOUCH      = NONE
SERIAL_OPEN       = NONE
BLE_CONNECT       = NONE
CONFIG_READ       = NONE
CONFIG_WRITE      = NONE
RESTORE_EXERCISE  = NOT_RUN

D-04 / D-05       = OPEN
P2_PILOT          = NOT_AUTHORIZED
PILOT_THRESHOLD   = NOT_FROZEN
FORMAL            = NOT_AUTHORIZED
```
