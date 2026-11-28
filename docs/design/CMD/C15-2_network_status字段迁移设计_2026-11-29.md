# C15-2 network.status 字段迁移设计（C 方案，2026-11-29）

> 文档状态：DRAFT / PENDING（设计提案，未评审通过，不构成实施授权）。
> 依据：字段不一致记录（`fddc639`）、修复评估（`5af5e7a`）、客户端消费者核查（`0dfe6ce`）。
> 范围：`network.status` / `device.status.network` 的 `net_mode`/`mode` 双字段迁移设计；不改源码、Contract、测试或设备。

## 1. 背景与证据

| 来源 | `network.status` | `device.status.network` | `config.get.network` |
|---|---|---|---|
| Contract `1.1-draft` | `net_mode` | `mode` | `net_mode` |
| 固件共享 builder（`main/cmd.c:1239`） | `mode` | `mode` | `net_mode` |
| 设备 wire（B0） | `mode` | — | — |
| T4 小程序文档 | `mode` | — | `net_mode` |
| 小程序代码 | 仅 `acceptance.js:917` 读 `mode`（诊断） | — | `net_mode` 多处 |
| 小程序 Contract | `net_mode` + `bluetooth`（落后） | — | — |

结论：字段语义在 Contract、固件、客户端代码/文档之间分裂；`network.status` 与 `device.status.network` 共用同一 builder，却存在两种 Contract 声明。

## 2. 方案目标

- `net_mode` 作为正式字段；
- `mode` 作为兼容字段，明确弃用；
- 两字段同源派生、值必须一致；
- 兼容现有 `mode` 消费者；C15-2 harness 可按 `net_mode` 工作；
- 设定明确的版本与移除门槛，避免永久双字段。

## 3. 字段定义

| 字段 | 状态 | 类型/取值 | 语义 |
|---|---|---|---|
| `net_mode` | **正式** | string；当前运行时 `sta`；`ap`/`apsta` 仅为历史兼容值 | 网络模式快照；当前固件强制 STA |
| `mode` | **兼容/弃用** | string；与 `net_mode` 同值 | 同一快照的旧字段；不得独立派生 |
| `device.status.network.net_mode` | 正式（新增） | 同 `net_mode` | 与 `network.status` 对齐 |
| `device.status.network.mode` | 兼容/弃用 | 同 `mode` | 保留给旧消费者 |

规则：

- 兼容阶段两字段必须同时存在且相等；任一缺失或冲突都不能静默择一。
- `mode` 不得用于新的业务判据；新代码使用 `net_mode`。
- `config.get.network.net_mode` 保持不变（该命令已是 `net_mode`）。

## 4. Contract 变更范围

| Contract 条目 | 变更 |
|---|---|
| `commands.network.status.data` | 保留 `net_mode`；新增 `mode`（deprecated，注明与 `net_mode` 同值） |
| `commands.device.status.data.network` | 保留 `mode`；新增 `net_mode`（正式，注明与 `mode` 同值） |
| `commands.config.get.data.network` | 不变（`net_mode`） |
| `errors/states/timing` | 不变 |

Contract 当前为 `1.1-draft`；是否按 minor 升级、是否先冻结 draft，按项目版本规则另行评审，不能为了双字段机械升级。

## 5. 固件变更

- 只改共享 builder `app_cmd_build_network_status()`，同一快照输出 `mode` 与 `net_mode`；
- 两字段值必须由同一 `snap.net_mode` 派生，禁止分别读取或分别转换；
- 不改变其他字段、不改变 `device.status.network` 语义、不新增命令；
- 构建与静态检查通过后，才进入 Host/设备验证。

## 6. Host / C15-2 harness

- `status_errors` 继续以 `net_mode` 为正式判据；
- `status_view` 同时记录 `mode`，用于兼容性证据；
- 两字段冲突、任一缺失：fail-closed（不静默取一个）；
- fixture 覆盖：
  1. 两字段同时存在且相等；
  2. 仅 `mode`；
  3. 仅 `net_mode`；
  4. 两字段冲突；
  5. 两字段都缺失；
- B0/B1–B4 在修复后重新授权并从 B0 重跑，旧 FAIL 不追溯改判。

## 7. 客户端同步（另一仓库，需单独授权）

| 文件 | 变更 |
|---|---|
| `utils/acceptance.js:917` | 优先读 `mode`，缺失时回退 `net_mode`（迁移期）；新版本改用 `net_mode` |
| 客户端 `contract/v1/commands.json` | `network.status` 增加/修正字段定义，移除 `bluetooth` 等陈旧声明（另行核对） |
| 新版本客户端 | 读取 `net_mode`；可保留 `mode` 回退 |

客户端仓库当前基线：`aa4a9cf`（本机）、`5ffe17b`（`github/main`，`bba65b5` 的祖先）；版本分布 `UNKNOWN`。

## 8. 迁移阶段

| 阶段 | 固件 | Contract | 客户端 |
|---|---|---|---|
| 当前 | 仅 `mode` | `network.status.net_mode` / `device.status.network.mode` 冲突 | 诊断读 `mode`；Contract 仍 `net_mode` |
| 兼容修复 | 双字段同值 | 两命令均明确正式/兼容 | 可继续读 `mode`；Contract 同步 |
| 迁移 | 双字段；`mode` deprecated | 标注 deprecated 与移除版本 | 新版本读 `net_mode`；旧版本读 `mode` |
| 移除 | 仅 `net_mode` | 移除 `mode` 声明 | 确认 adoption 窗口结束后移除旧读取 |

## 9. 弃用与移除门槛

移除 `mode` 前必须同时满足：

1. 客户端 Contract 已修正并发布；
2. `acceptance.js` 已具备 `net_mode` 读取/回退；
3. 有发布/adoption 证据表明旧版本低于可接受阈值（版本分布当前 `UNKNOWN`，不能假定）；
4. Contract 版本按规则升级并记录 breaking 影响；
5. 用户明确批准移除窗口；
6. 移除后 B0/B1–B4 重新验证。

不满足任一项，保持双字段，不删除旧字段。

## 10. 测试与验证

- Host：上述 5 类 fixture；全量 C15-2 Host + 干净 worktree；
- Contract：schema/字段一致性检查；
- 固件：构建、静态检查、设备身份/OTA 约束；
- 设备：修复后重新授权，B0 从零重跑；B1–B4 不沿用旧结果；
- 客户端：另一仓库构建/回归，单独授权；
- 版本/客户端 adoption：另行评审。

## 11. 风险与未决

- 已部署客户端版本分布 `UNKNOWN`；不能假定所有客户端安全；
- 客户端 Contract 仍有 `bluetooth` 等陈旧声明，属独立漂移；
- `device.status.network` 是否也需要双字段，需与 `network.status` 同步决定；
- Contract `1.1-draft` 的版本规则未冻结；
- 双字段若不同源派生，会产生冲突；必须 fail-closed。

## 12. 非目标与状态

- 本设计不修改源码、Contract、测试、客户端或设备；
- B0 保持原始 `FAIL`；阶段 B `STOP`；B5/B6 未批准；
- C15-2 `NOT_COVERED`；CMD-15 `TEST_PENDING`；历史 BUSY 未解释；
- `main@49e3f33` 未变。
