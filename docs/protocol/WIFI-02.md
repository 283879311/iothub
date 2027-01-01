# WIFI-02 小程序配网与主备网络回读

2026-12-31 · 基线 1.3.6（b88a77e8） · ESP32 候选 1.3.7 · BLE v1.0

## 1. 小程序接入步骤

每次 BLE 登录或固件升级、回退后，重新请求 `network.profile.list`。默认仍按原规则验证。仅在用户主动选择“只验证 Wi-Fi”时启用新模式。服务故障时不要静默降低验证条件。

| 判断 | 小程序行为 |
|---|---|
| `supports_tryconnect === true` | 可选板内记录，用 `network.profile.tryconnect`。仅列表读取成功才开放 |
| `supports_wifi_only === true` | 可在已登录 BLE 试连中显式传布尔 `wifi_only:true`。两项能力独立判断 |
| 只有第一项为真 | 可用板内密码，省略 `wifi_only`，走原验证 |
| 只有第二项为真 | 使用新输入的密码，可选仅验证 Wi-Fi |
| 字段缺失或类型不对 | 关闭对应功能。旧固件不要发送新字段，旧客户端无需适配即可运行 |

没有新 NVS 字段或迁移。请求沿用 v1 信封，顶层加当前 BLE 会话 token，下例为便于阅读省略 token。示例网络和任务均为虚构。响应仅展示与页面有关的字段。

### 能力发现

```json
{"id":"n1","version":"1.0","cmd":"network.profile.list","args":{}}
```

```json
{"id":"n1","ok":true,"data":{"supports_tryconnect":true,"supports_wifi_only":true,"profiles":[{"ssid":"Office","password_set":true},{"ssid":"Yard","password_set":true}]}}
```

### 两种入口任选其一

输入新密码时使用普通试连。将示意值替换为用户输入，开放网络显式传空字符串。仅验证 Wi-Fi 时省略密码会被拒绝。

```json
{"id":"n2","version":"1.0","cmd":"network.tryconnect","args":{"ssid":"Workshop","password":"<用户输入>","idempotency_key":"new-001","wifi_only":true}}
```

使用板内记录时只传 SSID、幂等键和可选的模式。SSID 按原 UTF-8 字节匹配，保留大小写、空格，不做 trim。禁止附带 password，包括空串和 null。记录已删除时提示刷新列表，不能当作开放网络重试。

```json
{"id":"n3","version":"1.0","cmd":"network.profile.tryconnect","args":{"ssid":"Yard","idempotency_key":"profile-001","wifi_only":true}}
```

```json
{"id":"n3","ok":true,"data":{"operation_id":"op-0000000000000001","state":"accepted"}}
```

同一操作重传复用幂等键，可能直接返回该任务的当前状态。更换网络、密码或模式须换新键。两种入口共享 BLE 键空间。MQTT 不能启用新模式，也不能提交 BLE 任务。

### 查询、提交和取消

受理响应等待 20 秒。每 500 ms 查询一次，示例继续使用板内记录。客户端观察窗口建议约 60 秒。设备受理阶段默认 45 秒，got_ip 待提交期 300 秒。以设备状态为准。

```json
{"id":"n4","version":"1.0","cmd":"operation.get","args":{"operation_id":"op-0000000000000001"}}
```

```json
{"id":"n4","ok":true,"data":{"operation_id":"op-0000000000000001","state":"got_ip","wifi_only":true,"link_generation":7,"stages_source":"snapshot","stages":{"wifi_connected":true,"ip_acquired":true,"internet_verified":false,"mqtt_connected":false},"probe":{"dns":"not_checked","tcp":"not_checked","tcp_attempts":0,"tcp_timeouts":0,"tcp_errno":0,"mqtt":"not_checked"}}}
```

- `accepted`、`connecting` 继续查。显式仅验证 Wi-Fi 时必须关联目标、取得有效 IPv4 并通过候选代次复核。静态地址还需确认无冲突。此模式不等待服务验证，后两项 false 表示本次未验证。
- 缺省或 false 沿用严格模式，配置了 MQTT 目标就需通过目标路径和会话验证，未配置目标沿用 skipped。字符串和数字形式的模式无效。
- 只对目标任务的 `got_ip` 发一次 apply。试连结束会恢复旧配置，确认依据是任务快照。此时查询实时状态可能看到旧 AP。提交不能改变验证模式。
- 用户放弃或观察超时且任务仍可取消时，用 `network.cancel` 传同一 operation_id。若为 `committing` 或提交响应丢失，先查询原任务。不要新建任务补写。`failed`、`cancelled`、`expired`、`success` 均结束轮询。cleanup_state 单独表示清理进度。

```json
{"id":"n5","version":"1.0","cmd":"network.apply","args":{"operation_id":"op-0000000000000001"}}
```

```json
{"id":"n5","ok":true,"data":{"operation_id":"op-0000000000000001","state":"success","saved":true,"applied":true}}
```

同一任务成功后再次提交只回放原结果，不再写入。确认保存后刷新 `config.get` 的 network 域、列表和 `network.status`，等待实际关联及 IP，单独更新 MQTT。提交后如果还没拿到 IP，显示“配置已保存，正在连接”。

## 2. 实际连接、服务与重试

```json
{"id":"n6","version":"1.0","cmd":"network.status","args":{}}
```

下面是主网 Yard 不可用、设备回退 Office 且目标端口超时的 BLE 响应节选。

```json
{
  "id":"n6","ok":true,
  "data":{
    "sta_ssid":"Yard","sta_connected":true,"sta_has_ip":true,"sta_ip":"192.0.2.31",
    "connected_ssid":"Office","connected_profile":1,"link_generation":12,
    "internet_verified":false,"net_verify_stage":"internet","mqtt_connected":false,
    "probe":{"dns":"ok","tcp":"timeout","tcp_attempts":3,"tcp_timeouts":3,"tcp_errno":116,"mqtt":"not_checked"},
    "last_link":{"generation":10,"uptime_ms":58000,"reason":8,"disconnect_trigger":"user_reconnect",
      "probe":{"dns":"ok","tcp":"ok","tcp_attempts":1,"tcp_timeouts":0,"tcp_errno":0,"mqtt":"ok"}},
    "retry":{"mode":"online","scheduled":false,"next_retry_ms":null,"fallback_allowed":true}
  }
}
```

此时显示“已保存 Yard，当前连接 Office，已取得 IP，MQTT 服务不可达”。`online` 指 Wi-Fi 取得 IP。端口超时无法证明整个互联网不可用，也无法据此判断令牌错误。

| 字段 | 判读 |
|---|---|
| `sta_ssid` | 持久化主网。运行时回退不改此值 |
| `sta_connected / connected_ssid / connected_profile` | 实际关联状态、名称、运行时下标。未关联为空串和 −1，未匹配记录也可为 −1。按名称判断主备，不能持久化下标 |
| `sta_has_ip / sta_ip / ip_conflict` | 地址状态。DHCP 下冲突为 unknown，静态地址探测可为 clear 或 conflict |
| `mqtt_connected / mqtt_last_error` | 当前代次的 MQTT 在线标志与最近错误。服务恢复优先使用在线标志 |
| `internet_verified / net_verify_stage / probe` | 本次链路的目标验证结论。未配置目标可为 skipped，历史探测失败与当前 MQTT 已恢复可以同时出现 |
| `link_generation` | 本次启动内的链路代次，断开、取得地址可换代。不能跨重启比较 |
| `last_link` | 启动后尚无已关联链路断开时为 null。后续保留最近一次断开前的 generation、uptime_ms、reason、disconnect_trigger 与 probe，下一次断开可覆盖 |
| `retry.mode` | pending 等待监控刷新，paused 暂停，waiting_config 无配置，startup 启动期，primary_only 仅主网，auto 完整重试，connecting 连接中，waiting_ip 等待地址，online 已取 IP |
| `retry.scheduled / next_retry_ms / fallback_allowed` | 后台 Wi-Fi 监控是否有定时、剩余毫秒或 null、策略是否允许备用。约每秒更新，不包含 MQTT 退避或驱动内立即重试。null 不显示倒计时 |

`probe` 见于 network.status、last_link 和有快照的 operation.get。DNS、TCP 结果为 not_checked、ok、failed、timeout。MQTT 结果为 not_checked、ok、timeout、rejected。tcp_attempts 与 tcp_timeouts 分别累计尝试和超时次数，tcp_errno 表示最后一次探测的系统错误。select 超时记录 ETIMEDOUT，客户端判断使用枚举，不绑定示例中的数字。新代次尚未完成探测时会显示 not_checked。

`disconnect_trigger` 的可选值为 trial_switch、trial_end、user_reconnect、config_apply、primary_retry、profile_switch、dhcp_timeout、link_loss。reason 为驱动原因，停止 Wi-Fi 时若缺少断开事件可为 0。不要只从 reason=8 推断用户操作或故障。服务探测失败不触发断开，自然不会生成一次虚构的丢链事件。

## 3. 恢复策略与 ThingsBoard

- 已保存 Wi-Fi 取得 IP 后即重置 Wi-Fi 退避。目标 DNS、TCP、MQTT 失败均保留局域网。临时故障由 MQTT 既有 2/5/10/20/30 秒退避处理，明确鉴权拒绝仍需纠正配置。不要为此反复切 Wi-Fi。
- 运行期 DHCP 多网遇到真实链路失效时，BLE 保持连接也允许扫描备用，按 5/10/30/60 秒监控退避。关联后无 IP 超过 15 秒时，有备选且自动连接取得操作权才能释放该关联。备用网不会自动改写主网。需要主动回主网时用 network.reconnect。
- 单主网或静态绑定在 BLE 连接期间保留 120 秒主网直连策略。无主网、已确认列表为空时等待配置变化。存储读取失败不当作空表。
- ThingsBoard 客户端属性保留 sta_ssid、sta_ip，增加 connected_ssid、connected_profile、sta_connected、sta_has_ip、link_generation、last_disconnect_trigger、last_disconnect_generation。自定义 MQTT 保持原属性集合。离线时无法实时发布，云端保留上次值，恢复 MQTT 后发布新快照。应结合平台在线状态、属性时间戳及 BLE 实时值展示。

## 4. 错误处理与验收

| 现象或错误 | 界面与动作 |
|---|---|
| not_found / storage_failed | 刷新板内列表或提示存储失败，不能清空密码后自动重试 |
| wrong_password / ap_not_found / timeout | 提示检查密码、网络可见性、DHCP 或静态探测超时。已关联但未取得 IP 时不能提交 |
| static_ip_pinned / ip_conflict | 先显式解除静态绑定，或修正冲突地址后重新试连 |
| internet_unverified / mqtt_unavailable / verify_timeout | 严格模式未通过，区分目标路径、会话和验证超时。用户可另行选择仅验证 Wi-Fi |
| busy / operation_state / forbidden | 查当前任务及来源。不要重复提交或跨通道接管 |

Host 使用模拟时钟、网络与存储，覆盖命令、异步任务、服务故障和恢复、来源隔离、主备策略与属性构造。真实设备仍需核验两种入口提交后断电重启、无 DHCP、BLE 持续连接下主备切换、错误令牌纠正和 ThingsBoard 恢复后的实际属性。测试前记录原主网、备用网及服务配置，按单独设备授权执行并恢复。
