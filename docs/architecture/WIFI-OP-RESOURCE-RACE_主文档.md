# Wi-Fi 网络与 owner fencing

> **文档状态：CURRENT（当前 Wi-Fi 架构、限制与验收入口）**
> 更新：2026-12-13；DNS token/回调章节：2026-12-07。产品行为以当前源码和 `contract/v1/` 为准；设备验收结论必须限定到对应设备、镜像和报告。

## 1. 范围与核心原则

本专题维护 STA 连接、网络操作并发、取消/过期恢复、自动连接和静态 IP 启动安全。

- operation 状态描述业务生命周期，不代表 Wi-Fi 驱动资源已释放。
- 任一时刻只能由当前 owner 发起受保护的 STA 状态变更操作。
- cleanup 未完成不得释放 owner；交接必须原子完成，不允许经过可被新操作抢占的 NONE 窗口。
- cleanup 失败进入粘性 `CLEANUP_FAILED`，AUTO/TRYX 不得绕过。
- watchdog 只能请求中止；不能在旧驱动调用仍可能执行时夺取 CLEANUP owner。
- 异步 worker 使用调度/受理时捕获的 operation 身份，不得执行时重新读取可能变化的上下文。

## 2. 当前 owner 模型

owner 状态：

| 状态 | 用途 |
|---|---|
| `NONE` | 当前无 STA 操作所有者 |
| `TRYX` | 显式 tryconnect 生命周期 |
| `AUTO` | 后台自动连接 |
| `APPLY` | 启动或显式配置应用 |
| `CLEANUP` | cancel/expire 后的恢复链；包含配置恢复全过程 |
| `CLEANUP_FAILED` | cleanup 无法可靠完成的粘性保护状态 |

关键规则：

1. owner 由统一仲裁锁保护；TRYX/AUTO/APPLY 释放时若已有 cleanup 请求，直接移交 CLEANUP。
2. cleanup 在 owner 空闲时直接取得 CLEANUP；owner 忙时登记请求，等待当前持有者在释放点移交。
4. CLEANUP 持有期间完成恢复配置，不在中途释放后重新 claim APPLY；最多执行 3 次，失败退避为 0.5s / 1s / 2s。
5. watchdog 在 CLEANUP 超过 12s 时重通知；超过 25s 只置 abort 请求，不夺取 owner。restart 任务仅在 `apply_cfg()` 已返回、没有在飞驱动调用的安全点消费 abort。
6. cleanup 三次失败、watchdog 安全中止或 cleanup 唤醒失败，均不得伪装成 NONE，必须进入 `CLEANUP_FAILED`。
7. `CLEANUP_FAILED` 阻止 AUTO/TRYX 发起 STA 操作；TRYX 返回 `cleanup_failed`。仅显式 `config.set`（effect=reboot）后重启或受控物理重启可清除，不得由后台自动连接清除。
8. 活动 operation 登记按 operation_id 匹配清除，旧 worker 不得清掉新 operation 的登记。异步任务使用调度/受理时捕获的 caller、op_id、generation，不得在执行时重读变化后的上下文。

## 3. 并发路径与保护边界

当前需要按 owner 约束的路径：

- **TRYX**：预扫描、候选连接、取消/完成时断开候选并恢复原配置；完成驱动收尾后才释放或移交。
- **CLEANUP**：cancel/expire 请求登记后，由 restart cleanup 任务持有 CLEANUP 完成恢复；operation 进入终态不等于资源已释放。
- **AUTO**：后台自动连接非阻塞 claim；owner 不可用时让出并等待 monitor 后续调度，不得阻塞 Wi-Fi 事件任务。
- **APPLY**：启动配置应用持有 APPLY；cleanup 内部的 apply_cfg 仍受外层 CLEANUP 保护。
- **事件/检测旁路**：任何直接触发 connect/disconnect/scan 等状态变更的旁路，都必须遵守 owner 仲裁；不得因其运行在事件任务而绕过所有权。

修改上述任一路径、STA 驱动调用点、owner 状态迁移、锁序或异步任务生命周期时，必须重新检查所有调用点的 owner 覆盖、失败出口和释放后的剩余栈路径。旧调用图使用固件 1.3-2ef2a38 行号，已不作为当前代码导航。

### 3.1 代码定位（以当前源码为准）

| 机制 | 符号与位置 |
| --- | --- |
| 配置锁（C） | `app_config_lock()` / `app_config_unlock()` — `main/config.c:211` |
| Wi-Fi 运行态锁（W） | `app_wifi_runtime_lock()` / `app_wifi_runtime_unlock()` — `main/config.c:225` |
| profile 锁（P） | `app_wifi_profiles_lock()` / `app_wifi_profiles_unlock()` — `main/config.c:239` |
| owner 仲裁与状态迁移 | `main/wifi_op_owner.c`（193 行） |

行号只用于快速定位；代码变化后以符号名为准，不把行号当契约。

### 3.2 DNS 查询回调生命周期与 token 归属

`main/netcheck.c` 的异步 DNS 查询使用每次查询递增的 token，规则如下：

1. token `0` 保留为“无查询”；每次 `dns_gethostbyname()` 前在 `s_dns.mux` 内递增 token，并把 token 作为 callback `arg` 带回。
2. callback 在 `s_dns.mux` 内比较 token；不匹配的迟到 callback（旧链路代次或同一代次内的旧查询）直接丢弃，不得写当前 `done`/`addr`/`ok`。
3. 轮询 `done` 必须在同一 `s_dns.mux` 内读取；不能把 `volatile` 当同步。
4. 等待结束后在锁内把回调地址复制到任务本地 `dns_addr`，TCP 探测只使用本地地址；不得在锁内做阻塞 DNS/TCP 操作。
5. cancel 或 generation 被取代时，等待循环退出；旧 callback 即使随后到达，也因 token 不匹配而不能复活旧查询。

验证入口是 `tests/netcheck`：lifecycle、`dns_race` generation 和 TSan poll-race 都已纳入 `run`；`old` 反例目标不计作回归通过。当前证据是 Host/TSan 级别，不代表新增设备网络验收。

### 3.3 WIFI-02 链路与服务

正式 STA 获得 IP 即清除自动连接尝试位图和退避。服务探测按链路代次归档，失败只影响诊断和旧模式试连判定。MQTT 的重启退避独立执行。断开前保留最近一次链路及探测结果。显式 BLE 仅验证 Wi-Fi 仍走 TRYX、同一 operation 和 APPLY 事务，提交依据只来自本任务的候选快照。

BLE 在线且 DHCP 存在备选时，自动恢复仍由 AUTO 调度。关联后超过 15 秒未取到 IP 会尝试取得 AUTO，再核对同一关联时间，才允许断开并尝试其他网络。静态绑定不扫描备用。空列表在读取成功后才暂停，配置或列表更新时失效。详见 [WIFI-02](../protocol/WIFI-02.md)。

## 4. 当前实现与风险结论

- B1–B5/C1–C3 的核心 fencing 规则已进入实现：释放即交接、CLEANUP_FAILED 粘性保护、AUTO 不得抢占 cleanup、worker 使用捕获的 caller/op_id/generation。
- watchdog 超时只置 abort 请求，owner 保持 CLEANUP；restart cleanup 在无在飞驱动调用的安全点消费 abort。
- S6-OWNER-STUCK 修复统一了 owner 状态迁移后的 cleanup 记账，补齐 restart kind/started 时间；cleanup 唤醒失败转入 `CLEANUP_FAILED`，不再回退 NONE；restart 任务保留状态不变量兜底。
- 纯状态机 host tests 曾由执行方报告 59 passed / 0 failed；该结果只证明相应状态机断言，不代替 ESP-IDF 构建或设备并发验收。
- 不得把代码复审、host tests、构建成功写成真机并发 PASS。

## 5. 现场验收证据入口

S6 当前状态、设备身份门禁、阶段 A/B 结论及操作授权边界统一见 [S6 现场验收总览](../status/S6现场验收总览.md)。本架构文档不重复维护设备验收状态；原始报告、烧录事故记录和镜像身份材料仍按该总览引用。不得将申请视为授权，也不得把局部 host/build 结果外推为真机并发 PASS。

## 6. 1.3 当前 Wi-Fi 相关验收边界

### 6.1 候选预扫描失败必须 fail-closed

旧问题 1.3-93 已在当前实现中落地：候选 AP 预扫描失败不再按“扫描为空/继续连接”处理，而是以 `wifi_scan_failed` 终止该路径。该错误已进入当前 Contract。后续若修改扫描、试连或错误映射，必须同时核对 `main/wifi.c`、命令错误映射和 `contract/v1/errors.json`；代码存在不等于当前设备回归已通过。

### 6.2 已关闭与不再维护的旧问题

旧 v1.2.1-37 的 STA 连接静默问题已由 1.3-08 记录修复，不再作为当前 OPEN 项。旧 Wi-Fi 网页连接向导（1.3-51）依赖已移除的 Web UI，不属于当前 1.3 产品功能或验收范围。

### 6.3 静态 IP 启动安全：M1/M2 当前状态与 M4 边界

- **M1 启动恢复**：`main/wifi.c` 已包含 `app_wifi_boot_apply_or_recover()`、`app_wifi_recover_from_apply_failure()`、RAM LKG、DHCP rescue、offline gate/quiesce 等路径。M1 的历史测试矩阵用于追溯覆盖面；不得据此宣称所有板级故障场景均已完成当前设备验收。
- **M2-01 静态 IPv4 校验**：已随 PR #8 合入 `main@0c89ffaf`。纯校验模块拒绝非连续掩码及 `/0`、`/31`、`/32`，要求 IP/网关有效单播、同子网、互不相同且不是网络/广播地址；失败发生在 NVS 写入和配置应用之前。
- **M2-02 静态 DNS 应用**：已随 PR #9 合入 `main@ba74c3cf`。静态应用按配置快照处理 MAIN/BACKUP DNS：空槽不写入（SKIP，保持现状），非空值执行 SET 并检查返回值；静态 DNS 设置失败进入 `static_set_dns`。**2026-12-13 设备执行修正**：IDF 的 `esp_netif_set_dns_info()` 拒绝 ANY（0.0.0.0），原“空槽清除/切换前清除”会导致 DHCP 启动失败；现改为空槽 SKIP 并移除 DHCP 预清除（static→DHCP 残留 DNS 为已知限制）。LKG 恢复使用调用方传入的完整配置快照。
- **M2-03 ARP 冲突三态**：已随 PR #10 合入 `main@cfca2a2b`。状态为 `unknown/clear/conflict`，通过加法字段 `network.status.ip_conflict` 输出，`device.status.network` 复用同一对象。worker 按 GOT_IP 请求捕获的链路代次运行；发布/补探测前复核静态模式、代次和链路，过期结果丢弃。在途探测不会立即取消。
- M2-01/02/03 的 Host、Build、CI 和设备验证边界以[固件 1.3 文档维护基线](../baseline/固件1.3文档基线_2026-11-18.md)中的各项合入记录为准；**M2-03 设备验证为 `NOT_RUN`**。代码合入或 Host/Build/CI 通过，不等于真实设备上的静态 IP、DNS 和 ARP 场景已验收。
- **M4 持久化两阶段提交/回滚尚未实现**：RAM LKG 与 DHCP rescue 是运行期启动恢复，不等于 NVS VALID/PENDING 两段提交；救援不会自动修正持久化静态配置，后续启动仍可能再次进入救援路径。M4 是否纳入 1.3 交付范围须单独决策，不在本次文档整理中扩展实现。
- M1 板级故障注入和恢复覆盖以[静态 reapply P0 设备验收报告](../archive/2026-11/静态reapply_P0设备验收报告_2026-11-05.md)与[P1 设备验收报告](../archive/2026-11/静态reapply_P1设备验收报告_2026-11-05.md)中的原始镜像、设备和场景为边界；不能从源码存在推导为完整设备验收通过。
### 6.4 N03/N07 时序注入缺口

旧 MQTT v1 真机回归的 38/40、0 FAIL、2 SKIP 中，N03/N07 因静态 IP 锁条件按预期跳过；底层路径有当时真机证据，但 harness 尚不能完成对应时序注入闭环。此项属于低优先级测试工具能力缺口，不得改写为产品功能 FAIL，也不得把 SKIP 计为 PASS。重新执行须按当前镜像、设备和授权建立新记录。

### 6.5 M2 静态网络语义与剩余验证边界

本节描述已合入的代码语义及尚未取得的设备证据。当前 M2-01/02/03 的实现状态不是待办；设备级验证仍单独记录。

| 项目 | 当前实现语义 | 剩余边界 |
|---|---|---|
| 静态 IPv4 参数校验（M2-01） | 连续掩码限定 `/1–/30`；IP/网关为有效单播、同子网、不同地址，且不得为网络/广播地址。非法参数在 NVS 写入/配置应用前拒绝。 | 当前有 Host、构建和 CI 证据；真实设备配置场景未由这些证据替代。 |
| 静态配置字段空串 | `sta_static_ip/gateway/netmask/dns1/dns2` 的配置层 `empty_keeps=true` 仍表示空字符串保留已保存值，不等于清除 NVS。DNS 应用计划中“空 DNS 槽清为 `0.0.0.0`”是 netif 应用语义，二者处于不同层。 | 没有通过空字符串清除持久化静态字段的语义；如需要，须另行设计显式清除操作，不复用现有空串语义。 |
| DHCP client 停止 | 静态应用检查 `esp_netif_dhcpc_stop()` 返回值；除 `ESP_ERR_ESP_NETIF_DHCP_ALREADY_STOPPED` 外的失败会中止静态应用并进入恢复决策。 | 设备异常路径仍需按独立设备验收计划覆盖。 |
| DNS 应用（M2-02） | 静态应用按配置快照处理 MAIN/BACKUP：空槽 SKIP（不写入），非空槽 SET 并检查 `esp_netif_set_dns_info()` 返回值；失败阶段 `static_set_dns`。**2026-12-13 修正**：IDF 拒绝 ANY（0.0.0.0），已移除空槽清除与 DHCP 预清除；static→DHCP 残留 DNS 为已知限制。DHCP option 6 可覆盖可用值。 | Host/source guard 与构建证据；C8E4 设备启动回归已由该修正解除，但仍无完整的设备级 DNS 切换验收。 |
| ARP 冲突检测（M2-03） | `UNKNOWN`：未检查、检查中、前置失败、MAC 不可用、任务创建失败或 DHCP 模式；`CLEAR`：检查完成且无 ARP 项，或应答 MAC 为自身；`CONFLICT`：确认应答来自其它 MAC。旧链路代次的结果不会发布。 | Host/CI/Build 已通过；真实局域网中的无冲突、冲突、检测失败及重连场景设备验证为 `NOT_RUN`。已启动的在途探测不会立即取消，只在发布前丢弃过期结果。 |
| 状态可观察性 | `network.status.ip_conflict` 是加法字段；`device.status.network` 复用同一 network 状态对象。 | 字段已实现并进入 Contract；客户端提示和现场行为仍须结合真机结果验收。 |
| 静态模式 tryconnect | `app_cmd_static_switch_blocked()` 阻止静态 IP 模式下切换不同 SSID 或请求 DHCP trial，返回 `static_ip_pinned`。 | 不改变当前限制；如产品以后要支持临时 DHCP trial，须独立评审恢复和持久化语义。 |

M2 合并不表示 M4 已实现，也不把 `DEVICE=NOT_RUN` 改写成 PASS。新增设备验证须绑定当前固件完整 SHA、设备、网络场景和原始证据，并取得单独授权。
