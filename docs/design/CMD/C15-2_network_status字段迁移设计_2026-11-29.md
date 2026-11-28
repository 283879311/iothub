# C15-2 network.status 字段统一设计（单字段 `net_mode`，2026-11-29）

> 文档状态：DRAFT / PENDING（设计提案，未评审通过，不构成实施授权）。
> 本版取代 2026-11-29 早先的 C 双字段方案（`3900872`）：新开发项目、无存量设备，取消双字段、弃用周期和 adoption 窗口。
> 依据：字段不一致记录（`fddc639`）、修复评估（`5af5e7a`）、客户端消费者核查（`0dfe6ce`）。
> 范围：`network.status` / `device.status.network` 的字段统一；不改源码、Contract、测试或设备。

## 1. 背景与证据

| 来源 | `network.status` | `device.status.network` | `config.get.network` |
|---|---|---|---|
| Contract `1.1-draft` | `net_mode` | `mode` | `net_mode` |
| 固件共享 builder（`main/cmd.c:1239`） | `mode` | `mode` | `net_mode` |
| 设备 wire（B0） | `mode` | — | — |
| T4 小程序文档 | `mode` | — | `net_mode` |
| 小程序代码 | 仅 `acceptance.js:917` 读 `mode`（诊断） | — | `net_mode` 多处 |
| 小程序 Contract | `net_mode` + `bluetooth`（落后） | — | — |

`app_cmd_build_network_status()` 同时服务两个命令，Contract 却分别声明 `net_mode`/`mode`；客户端代码与 T4 文档使用 `mode`，客户端 Contract 与服务端 Contract 的 `network.status` 使用 `net_mode`。

## 2. 决策

| 项 | 决策 |
|---|---|
| 正式字段 | **`net_mode`** |
| `mode` | 当前固件实现中的**错误字段**；统一修正为 `net_mode`，不作为长期兼容字段 |
| 双字段 | **不采用** |
| 弃用周期 / adoption 窗口 | **不需要**（无存量设备/固件群体） |
| `network.status` / `device.status.network` | 共用 builder，统一输出并声明 `net_mode` |
| Host | 严格按 `net_mode` 验收，不接受 `mode` 回退 |
| 客户端 | 同步改读 `net_mode`，删除 `mode` 依赖；客户端仓库单独授权 |

## 3. 修改范围

| 范围 | 目标 |
|---|---|
| Contract `commands.network.status.data` | 保持 `net_mode`；不再声明 `mode` |
| Contract `commands.device.status.data.network` | `mode` → `net_mode` |
| Contract `commands.config.get.data.network` | 保持 `net_mode`，不变 |
| 固件 `app_cmd_build_network_status()` | 只输出 `net_mode`；删除 `mode` |
| C15-2 Host `status_errors/status_view` | 只认 `net_mode`；不接受 `mode` 回退 |
| `tools/ble_p0/config_schema_check.py` | `network_status.get("mode")` → `net_mode` |
| T4 小程序协议文档 | `network.status.mode` → `net_mode` |
| 客户端 `utils/acceptance.js:917` | 读 `net_mode`；删除 `mode` |
| 客户端 `contract/v1/commands.json` | `network.status` 同步 `net_mode`；另行核对 `bluetooth` 等漂移 |

**不在本次范围**：

- `config.set` 输入中的 `net_mode` 别名/相关字段；
- `network.scan`、`bluetooth` 域或其他命令的 `mode` 字段；
- `config.get.network.net_mode`（保持不变）。

这些必须按各自 Contract 和消费者单独核对，不能仅凭名称相似一并修改。

## 4. 固件实现要点

- 只改共享 builder，同一快照派生 `net_mode`，不新增第二字段；
- 删除 `mode` 输出，不保留隐式兼容；
- 不改变其他字段、不新增命令、不改变 operation 状态机；
- 构建、静态检查和 Host 测试通过后才进入设备验证。

## 5. Host / C15-2 判据

- `status_errors` 只认 `net_mode`；
- `status_view` 不再读取/记录 `mode`；
- fixture 覆盖：
  1. `net_mode="sta"` 正常；
  2. `net_mode` 缺失 → fail；
  3. `net_mode` 异常值 → fail；
  4. 仅有 `mode`（旧 wire）→ fail（不兼容回退）；
  5. `net_mode` 与 `mode` 同时存在时，`mode` 必须被忽略或视为异常（按最终判据，不允许静默择一）；
- B0/B1–B4 在修复后重新授权并从 B0 重跑，旧 FAIL 不追溯改判。

## 6. 客户端同步（另一仓库，需单独授权）

- `utils/acceptance.js:917`：改为读取 `net_mode`，删除 `mode`；
- 客户端 Contract：`network.status` 同步 `net_mode`；`bluetooth` 等陈旧声明另行核对；
- 客户端规则/文档跟随硬件规则；
- 客户端仓库当前基线：`aa4a9cf`（本机）、`5ffe17b`（`github/main`）；`bba65b5` 为其祖先；
- 客户端版本分布 `UNKNOWN`，但本项目无存量设备依赖，按开发期同步处理。

## 7. 协议版本

- Contract 当前 `1.1-draft`；
- 本次是 draft 基线内的字段修正还是需要 minor 升级，按项目版本兼容规则评审，不能机械升级；
- 不保留双字段，不需要为兼容旧字段单独升版本；
- 修复后 Contract 两处字段必须一致，避免再次出现同一 builder 两种声明。

## 8. 验证顺序

1. 主仓 Contract 两处字段统一；
2. 固件共享 builder 修改；
3. Host fixture/判据修改 + 全量 Host + 干净 worktree；
4. 重新授权设备验证，B0 从零重跑；B1–B4 不沿用旧结果；
5. 客户端仓库单独修改/验证；
6. 客户端 Contract、T4 文档、工具同步完成后再评估整体一致性。

## 9. 风险

- `device.status.network.mode` 的消费者可能未知；需在修改前做只读 inventory；
- `config_schema_check.py`、T4 文档、客户端诊断均依赖 `mode`，必须同步修改，否则工具/文档漂移；
- 若客户端未同步升级，T4 诊断显示 `-`，不影响 PASS/FAIL，但文档/规则会不一致；
- 不修改非共享 builder 的其他 `mode` 字段，避免扩大范围。

## 10. 非目标与状态

- 本设计不修改源码、Contract、测试、客户端或设备；
- B0 保持原始 `FAIL`；阶段 B `STOP`；B5/B6 未批准；
- C15-2 `NOT_COVERED`；CMD-15 `TEST_PENDING`；历史 BUSY 未解释；
- `main@49e3f33` 未变。
