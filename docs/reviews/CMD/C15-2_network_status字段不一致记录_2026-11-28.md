# C15-2 network.status Contract/固件字段不一致记录（2026-11-28）

> 文档状态：CURRENT（问题与决策记录）。
> 基线：执行基线 `4e362b8` 的已提交 Contract；未使用工作区其他会话的未提交 Contract 修改。
> 结论：正式字段为 **`net_mode`**；固件实际 wire 的 **`mode`** 记录为实现偏差；Host 不修改，B0 保持 `FAIL/status_inconsistent`，阶段 B STOP。

## 1. 事实核对

| 来源 | 字段 |
|---|---|
| `contract/v1/commands.json`（`4e362b8`）`network.status.data` | 声明 **`net_mode`** |
| `main/cmd.c:1239`（`app_cmd_build_network_status`） | 实际发布 **`mode`** |
| 设备真实 wire（B0 实测） | `{"mode":"sta", ...}`，无 `net_mode` |
| Host `status_view`/`status_errors` | 按 Contract 读取 `net_mode` |

B0 实测结果：

- 设备身份、REST 绑定、observer 基线、STA/MQTT 状态均正常；
- `status_net_mode_not_sta`（`net_mode` 为 `None`）；
- verdict `FAIL/status_inconsistent`；`write_count=0`；未发送 `network.tryconnect`。

## 2. 定性

这是 **Contract 与固件实现不一致**，不是设备网络状态异常，也不是单纯 Host 判据笔误：

- Contract 是当前已提交协议基线，声明 `net_mode`；
- 固件实际发布 `mode`，与 `device.status.network.mode` 的命名一致；
- Host 按 Contract 实现，因此在真实 wire 上无法解释正常 STA 状态。

正式执行报告（`84f8f41`）中的“Host 字段映射缺陷”表述，应结合本记录理解为“Host 按 Contract 实现，但 Contract 与固件 wire 不一致”。

## 3. 决策

| 项 | 决策 |
|---|---|
| 正式协议字段 | **`net_mode`** |
| Contract | **保持基线声明，不修改** |
| 固件 wire `mode` | 记录为**实现偏差**，不提升为正式字段 |
| Host | **不修改**；不静默把 `mode` 当作正式字段，不做临时兼容层 |
| 双字段 | 不允许隐式 `mode` + `net_mode` 双写/双读 |
| B0 | 保持 `FAIL/status_inconsistent` |
| 阶段 B | STOP；B1–B4 未执行 |

理由：不能因为当前固件实现与 Contract 不一致，就反向改变正式协议定义；否则会影响已有消费者，并把实现偏差变成未经审查的协议变更。

## 4. 影响

- 当前固件下，B0–B4 无法按 Contract 通过；阶段 B 无法继续。
- 不做 Host 兼容层，避免 B0 表面通过但协议仍不一致。
- 如后续决定保留 `mode`，必须另行提出协议版本迁移方案，不能在当前基线隐式双字段化。
- C15-2 仍 `NOT_COVERED`；CMD-15 仍 `TEST_PENDING`；历史 BUSY 未解释。

## 5. 后续修复顺序（未授权实施）

1. 单独评估固件修复：让固件按 Contract 返回 `net_mode`；或另行提出协议版本迁移。
2. 修复后进行 Host 全量测试与干净 worktree 复验。
3. 重新申请设备测试授权，从 B0 重新开始；本轮 P11/P12 单项通过、B0 FAIL 的结果不得沿用为新一轮 PASS 证据。
4. B5/B6 继续保持未批准。

## 6. 证据

| 文件 | SHA256 |
|---|---|
| `B0.json` | `f94278404e7f781d052b0a04c5554e7d6a9282d09409888c673d9c5f8a6a976d` |
| `B0.log` | `10cc15e435a82f400d5a4dce1576897c94a59b1e37f020207e9b0cf63d610d9e` |
| `P11_P12.json` | `9408e37cb9590d9d6079f0d666148db0c3399dc3a06a168612afbbb2fb9a62ca` |
| 正式执行报告 | `84f8f419d74af6c3cd77d1cb2d92a7272bb33a73` |

原始证据目录：`/tmp/c152_stageb_formal_20261128/`（本地；含 SSID/IP，未入库）。

## 7. 状态

| 项 | 状态 |
|---|---|
| `main` | `49e3f33`，未变 |
| 执行基线 | `4e362b8` |
| P11/P12 | PASS（单项） |
| B0 | FAIL/status_inconsistent |
| B1–B4 | 未执行 |
| B5/B6 | 未批准、未执行 |
| 阶段 B | STOP |
| Contract/固件/Host 源码 | 均未修改 |
