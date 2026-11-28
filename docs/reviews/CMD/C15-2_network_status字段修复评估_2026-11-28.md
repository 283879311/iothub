# C15-2 network.status 字段修复评估（2026-11-28）

> 文档状态：CURRENT（只读评估，尚未授权实施）。
> 基线：执行 `4e362b8`（Contract `1.1-draft`）。
> 结论：字段冲突不只在 Contract 与固件之间，Contract 自身对同一 builder 的两个命令声明也不一致；修复前必须先做协议字段决策，不能直接改固件或 Host。
> 2026-11-29 方向修正：新开发项目无存量设备，**C（双字段）撤回**；采用单字段 `net_mode`，见 [字段统一设计](../../design/CMD/C15-2_network_status字段迁移设计_2026-11-29.md)。下文的 C 推荐仅保留为历史评估记录。

## 1. 证据

| 来源 | `network.status` | `device.status.network` | `config.get.network` |
|---|---|---|---|
| `contract/v1/commands.json`（`4e362b8`） | **`net_mode`** | **`mode`** | **`net_mode`** |
| 固件 `main/cmd.c` | **`mode`**（`app_cmd_build_network_status`，`:1239`） | 同一 builder，**`mode`** | **`net_mode`**（独立 builder） |
| 设备真实 wire（B0） | **`mode`** | — | — |
| `docs/protocol/BLE微信小程序交互协议_T4_2026-10-24.md` | **`mode`**（§6.3） | — | **`net_mode`**（§config.get） |

固件 `app_cmd_build_network_status()` 同时被 `network.status`（`cmd.c:2463`）与 `device.status.network`（`cmd.c:1547`）使用，因此这两个命令的 wire 字段必然一致；Contract 却分别声明 `net_mode` 与 `mode`。

消费者对照：

| 消费者 | 期望字段 |
|---|---|
| `tools/review/c152_telemetry_rest.py` | `net_mode`（按 Contract；B0 因此失败） |
| Host C15-2 fixture | `net_mode` |
| `tools/ble_p0/config_schema_check.py` | `mode`（`network_status.get("mode")`） |
| T4 小程序协议文档 | `mode`（`network.status`） |
| `config.get.network` 消费者 | `net_mode`（另一命令，不受影响） |

客户端只读核查（2026-11-28，见 [小程序 network.status 消费者核查](C15-2_小程序network_status消费者核查_2026-11-28.md)）：`utils/acceptance.js:917` 仅读 `mode` 用于诊断显示；未发现 `network.status.net_mode` 消费者；客户端 Contract 在 `aa4a9cf`/`bba65b5`/`5ffe17b` 仍声明 `net_mode`；版本分布 `UNKNOWN`。

## 2. 定性

- 不是设备网络异常：wire `mode="sta"` 与 STA 语义一致。
- 不只是 Host 判据笔误：Host 按 Contract 实现。
- **Contract 内部不一致**：同一 firmware builder 的两个命令被声明为不同字段。
- **协议文档与 Contract 冲突**：T4 文档 `network.status` 写 `mode`，Contract 写 `net_mode`。
- 现有工具也存在分裂：`config_schema_check` 用 `mode`，C15-2 harness 用 `net_mode`。

因此“修固件返回 `net_mode`”会同时影响 wire、T4 协议文档、`config_schema_check` 及可能的外部小程序；“改 Contract 为 `mode`”会推翻此前“正式字段为 `net_mode`”的决策。必须先确定权威口径。

## 3. 选项

| 选项 | 内容 | 影响 | 风险 |
|---|---|---|---|
| A. Contract 更正为 `mode` | 只改 `network.status` Contract 条目；固件/Host 跟随 `mode` | 与固件、T4 文档、`config_schema_check` 一致；C15-2 harness 需改 | 推翻“正式字段 net_mode”决策；需协议变更授权 |
| B. 固件直接改为 `net_mode` | 改共享 builder，使 `network.status`/`device.status.network` 都返回 `net_mode` | 与 Contract 一致；需同步 T4 文档、工具、客户端 | 破坏使用 `mode` 的现有客户端/工具；`device.status.network` Contract 也要改 |
| C. 显式双字段 + 版本迁移 | 新增 `net_mode`，保留 `mode` 一个版本，声明弃用与移除版本；Contract/文档同步 | 兼容现有 `mode` 消费者；C15-2 可用 `net_mode` | 必须显式协议版本升级与迁移窗口，不能隐式双字段 |
| D. 不修 | 维持现状 | C15-2 B0 永久 FAIL，阶段 B 无法继续 | 阻塞 C15-2 验收 |

## 4. 评估建议

按已定“正式字段 `net_mode`”决策，**选项 A 与决策冲突**；可选 B 或 C：

- 若确认外部小程序/工具**没有**依赖 `network.status.mode`，选 **B**（单字段重命名 + 协议版本/文档同步）最简单；
- 若已有消费者依赖 `mode`，选 **C**（显式双字段、版本升级、弃用 `mode` 后移除），避免破坏兼容；
- **不要**在未升版本、未改文档的情况下直接把 `mode` 当作 `net_mode` 兼容层；也不要隐式双字段化。

在协议决策前，不建议改固件或 Host；C15-2 保持 `NOT_COVERED`，阶段 B 保持 STOP。

## 5. 若选 B/C 的实施与验证要点（未授权）

1. 固件：`app_cmd_build_network_status()` 统一字段；若选 C，同时输出 `mode` 与 `net_mode`，值必须一致；
2. Contract：`network.status` 与 `device.status.network` 同步；如双字段，明确弃用/移除版本；
3. 文档：T4 小程序协议、BLE 协议规范、设计/验收文档同步；
4. Host：
   - fixture 覆盖 `mode` only、`net_mode` only、两者同时且一致、两者冲突、缺失；
   - 冲突时 fail-closed，不静默择一；
5. 设备：镜像身份/OTA 约束下重新授权；B0 从零重跑，B1–B4 不能沿用旧结果；
6. 客户端镜像更新（小程序）属于另一仓库，需单独授权。

## 6. 未决问题

- 客户端代码已核查：仅 `utils/acceptance.js:917` 读 `network.status.mode`（诊断显示）；未发现 `network.status.net_mode` 消费者；但部署版本分布 `UNKNOWN`（仅 `aa4a9cf`/`bba65b5`/`5ffe17b` 可核对）。
- Contract `1.1-draft` 的字段修正是否按 minor 版本处理？
- 是否接受一个版本的显式双字段（C），还是要求单字段切换（B）？
- `device.status.network.mode` 是否也要随 B 一起改？（当前 Contract 与 wire 都是 `mode`）

## 7. 状态

- 未修改固件、Contract、Host、测试或文档（仅本评估）。
- 未连接设备、未查询 TB、未执行 B0–B6、未发送 `network.tryconnect`。
- 正式执行结果保持：P11/P12 PASS；B0 FAIL；阶段 B STOP。
- `main@49e3f33` 未变；B5/B6 未批准。
