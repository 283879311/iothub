# C15-2 network.status 字段统一设计（单字段 `net_mode`，2026-11-29）

> 文档状态：DRAFT / PENDING（设计提案，未评审通过，不构成实施授权）。
> 本版基于 `c8ecbe2`，将三项评审关注点的只读核对结论及拟定决议落入设计；不代表设计评审已通过。
> 本设计取代 2026-11-29 早先的 C 双字段方案（`3900872`）：新开发项目、无存量设备，取消双字段、弃用周期和 adoption 窗口。
> 依据：字段不一致记录（`fddc639`）、修复评估（`5af5e7a`）、客户端消费者核查（`0dfe6ce`）及本轮只读核对结论。
> 范围：`network.status` / `device.status.network` 的字段统一设计；本次仅修改设计文档，不改源码、Contract、测试或设备。

## 1. 背景与证据

| 来源 | `network.status` | `device.status.network` | `config.get.network` |
|---|---|---|---|
| 主仓 Contract `1.1-draft` | `net_mode` | `mode` | `net_mode` |
| 固件共享 builder（`main/cmd.c:1239`） | `mode` | `mode` | `net_mode` |
| 设备 wire（B0） | `mode` | — | — |
| T4 小程序文档 | `mode` | — | `net_mode` |
| 小程序代码 | `acceptance.js:917` 读取 `mode`（仅诊断） | 无代码读取 | `net_mode` 多处 |
| 小程序 Contract | `net_mode`（另有陈旧声明） | `mode` | — |

`app_cmd_build_network_status()` 同时服务 `network.status` 与 `device.status.network`。主仓 Contract 对两条路径分别声明 `net_mode` 与 `mode`，与共享 builder 的实际输出不一致。

### 历史来源核对

- Contract 文档自 `54e321a`（2026-11-10）首次引入四件套时即为 `1.1-draft`；仓库历史中该值仅出现一次，未发现曾发布或冻结的 `1.0` Contract 文档。
- `version: "1.0"` 是 wire envelope 版本；`device.info.protocol_versions: ["1.0"]` 对应 wire 协议版本，不是 Contract 文档版本。
- `network.status.data.net_mode` 在 `54e321a` 首版 Contract 中已声明。
- `device.status.network.mode` 是后续 `1f1fd1a` 才加入的声明。因此固件 `network.status` 返回的 `mode` 从未符合 Contract；后加入的 `device.status.network.mode` 则形成了同一 builder 的 Contract 内部不一致。
- 现行架构/基线文档明确 Contract 尚未冻结；`states.json` 中的 minor 条款位于 `got_ip_semantics` 对象内，只适用于该语义，不构成字段命名的通用版本规则。
- 仓库未发现独立的协议版本管理规则文档。可引用的流程依据为 `AGENTS.md` §4；不得把局部 `states.json` 条款扩写成通用 SemVer 规则。

## 2. 决策

| 项 | 决策 |
|---|---|
| 正式字段 | **`net_mode`** |
| `mode` | 当前固件 `network.status` 输出中的**实现错误字段**；统一修正为 `net_mode`，不是历史合法字段或兼容字段 |
| 双字段 | **不采用** |
| 弃用周期 / adoption 窗口 | **不需要**（新开发项目，无量产设备/存量设备约束） |
| `network.status` / `device.status.network` | 共用 builder，统一输出并声明 `net_mode` |
| Host | 对 `network.status` 严格执行字段集合断言；不接受 `mode` 回退或并存 |
| 协议版本 | wire `version: "1.0"` 不变；Contract `contract_version: "1.1-draft"` 保持不变 |
| 变更定性 | draft 基线内的实现缺陷修正与声明一致性修正；不构成对已发布 Contract 的兼容性变更 |
| 客户端 | 同步改读 `net_mode`，删除本路径的 `mode` 依赖；客户端仓库单独授权 |

本次不升级 Contract minor 的依据是：Contract 从首版起即为 `1.1-draft`，从未冻结；`net_mode` 自首版即是 `network.status` 的声明字段；固件 `mode` 从未符合该声明。该结论是基于当前仓库历史和未冻结状态作出的本次设计决议，**不表示项目已有一套通用 SemVer 字段变更规则，也不表示已完成正式版本发布流程**。若将来冻结 `1.1`，本次修正必须纳入冻结基线。

## 3. 修改范围

| 范围 | 目标 |
|---|---|
| 主仓 Contract `commands.network.status.data` | 保持 `net_mode`；不声明 `mode` |
| 主仓 Contract `commands.device.status.data.network` | `mode` → `net_mode` |
| 主仓 Contract `commands.config.get.data.network` | 保持 `net_mode`，不变 |
| 固件 `app_cmd_build_network_status()` | 只输出 `net_mode`；删除 `mode` |
| C15-2 Host `status_errors/status_view` | 只认 `net_mode`；不接受 `mode` 回退或并存 |
| `tools/ble_p0/config_schema_check.py` | `network_status.get("mode")` → `net_mode`；这是主仓实施的强制同步项 |
| T4 小程序协议文档 | `network.status.mode` → `net_mode` |
| 客户端 `utils/acceptance.js:917` | 诊断读取改为 `net_mode`；删除本路径的 `mode` 读取 |
| 客户端 `contract/v1/commands.json`（契约事实源） | `device.status.network.mode` → `net_mode`；`network.status` 保持 `net_mode`；其他陈旧声明另行核对，不并入本次 |
| 客户端 `tools/gen_contract_data.js`（生成工具） | 按既定流程运行，不因本次字段修正修改生成逻辑 |
| 客户端 `contract/v1/data.js`（确定性生成物） | 由生成工具重新生成，不手工编辑；生成差异按 §6 门禁核验 |

**不在本次范围**：

- `config.set` 输入中的 `net_mode` 别名及其 `mode` 输入语义；
- `network.scan`、`bluetooth` 域或其他命令的 `mode` 字段；
- `config.get.network.net_mode`（保持不变）；
- 客户端 Contract 中 `bluetooth` 等其他陈旧声明；
- 历史测试结果、历史 JSON 和原始证据。

这些必须按各自 Contract 和消费者单独核对，不能仅凭名称相似一并修改。历史结果目录中的原始 JSON（包括旧响应中的 `"mode":"sta"`）属于证据，不得为匹配新判据而改写。

## 4. 固件实现要点

- 只改共享 builder，同一快照派生 `net_mode`，不新增第二字段；
- 删除 `mode` 输出，不保留隐式兼容；
- 不改变其他字段、不新增命令、不改变 operation 状态机；
- 验收必须确认共享 builder 的实际输出，并覆盖两个调用路径（`network.status` 与 `device.status.network`），不能只验证其中一个命令；
- 构建、静态检查和 Host 测试通过后才进入设备验证。

## 5. Host / C15-2 判据

对 **`network.status.data`** 执行字段集合断言：

1. `net_mode` 必须存在，且类型必须为 string；
2. `mode` 必须不存在；
3. 只要 `mode` 出现即 FAIL，无论其值与 `net_mode` 相同、不同，或 `mode` 本身为非法类型/非法值；
4. 不做 `mode` 回退、不在两个字段间择一，也不因两值相同而放行；
5. 该断言只适用于 `network.status` 响应，不适用于 `config.get.network.net_mode`、`config.set` 的 `mode` 别名、`network.scan`、`bluetooth` 等其他语义字段。

fixture 至少覆盖：

- `net_mode="sta"` 且不存在 `mode`：按其他条件判定正常；
- `net_mode` 缺失：FAIL；
- `net_mode` 类型错误或值异常：FAIL；
- 仅有 `mode`：FAIL；
- `net_mode` 与 `mode` 同时存在且值相同：FAIL；
- `net_mode` 与 `mode` 同时存在且值不同：FAIL；
- `mode` 单独存在且类型/值非法：仍因字段存在而 FAIL。

由于两个命令共用 builder，若 builder 残留双字段，`network.status` 的字段集合断言必然失败；但实施集成验收仍须检查 builder 输出，并分别确认 `network.status` 与 `device.status.network` 两条 wire 路径均只输出 `net_mode`。这不是要求为 `device.status.network` 复制一套 Host 判据。

B0/B1–B4 在修复后重新授权并从 B0 重跑；旧 FAIL 不追溯改判。

## 6. 客户端同步（另一仓库，需单独授权）

只读 inventory 基线为客户端仓库 `aa4a9cf`（本机）；此前远端 `github/main` 为 `5ffe17b`，`bba65b5` 是其祖先。客户端部署版本分布仍为 `UNKNOWN`；按本项目无存量设备前提，不构成兼容性约束。

本次已识别的客户端同步项：

- `utils/acceptance.js:917`：当前唯一读取 `network.status.mode` 的代码消费者，仅用于诊断快照/文本，不参与 PASS/FAIL；改为读取 `net_mode`；
- 生成链：`contract/v1/commands.json`（契约事实源）→ `tools/gen_contract_data.js`（生成工具）→ `contract/v1/data.js`（运行时生成物，禁止手改）；
- `contract/v1/commands.json`：`network.status` 保持 `net_mode`；将 `device.status.network.mode` 改为 `net_mode`；
- `contract/v1/data.js:631`：仅作为当前声明不一致在生成物中的证据位置，不是契约事实源；不得直接编辑，必须由生成工具重新生成；
- 生成差异门禁：
  1. 修改源文件前记录客户端仓基线（`aa4a9cf`）及相关文件哈希；
  2. 运行 `tools/gen_contract_data.js`，检查 `data.js` 的完整 diff；
  3. 仅接受本次字段修正相关变化；
  4. 若生成结果同时包含其他历史差异，不得混入本次字段修复，也不得手工修改生成物来掩盖差异；
  5. 出现第 4 条时暂停客户端实施，先查明生成物与源文件的历史漂移，再决定是否将无关生成物刷新拆为独立变更；
- `utils/bmirror.js`、`pages/netcfg/netcfg.js`、`utils/netdiag.js` 已读取 `net_mode` / `config.network.net_mode`，无需因本次变更改动；
- 全部 `deviceStatus()` 调用点只读取 `.ble` / `.heap` / `.stack` / `.partition`，未发现 `.network.mode` 代码读取；
- 客户端 Contract 的 `bluetooth` 等其他陈旧声明另行核对，不纳入本次。

客户端仓库的任何修改和验证均须单独授权，不由主仓实施授权自动覆盖。

## 7. 协议版本决议

- wire envelope `version: "1.0"` 保持不变；它是 wire 协议版本，不是 Contract 文档版本。
- Contract `contract_version: "1.1-draft"` 保持不变，不升 minor。
- 依据：Contract 自 `54e321a` 首次引入即为 `1.1-draft`，历史中未发现已发布/冻结的 `1.0` Contract；`network.status.net_mode` 自首版即已声明；固件 `network.status.mode` 从未符合 Contract；`device.status.network.mode` 是后续 `1f1fd1a` 才加入的声明。
- 因此本次定性为未冻结 draft 基线内的实现缺陷修正与声明一致性修正，不构成对已发布 Contract 的兼容性变更。
- `states.json` 中 minor 条款只作用于 `got_ip_semantics`，不能作为字段命名升级规则；仓库没有独立的通用协议版本管理规则文档。本次版本判断不应被误读为已按通用 SemVer 规则处理。
- 若未来冻结 Contract `1.1`，本次单字段 `net_mode` 修正必须包含在冻结基线中；冻结前若版本管理规则另有正式决议，应按届时规则重新核对。

## 8. 验证顺序

1. 主仓 Contract 两处字段统一；
2. 固件共享 builder 修改；
3. 同步 `tools/ble_p0/config_schema_check.py`、T4 文档；
4. Host fixture/判据修改 + 全量 Host + 干净 worktree；
5. 检查共享 builder 和两个命令 wire 路径均只输出 `net_mode`；
6. 重新申请设备验证授权，B0 从零重跑；B1–B4 不沿用旧结果；
7. 客户端仓库单独授权修改/验证；
8. 客户端 Contract、T4 文档、工具同步完成后再评估整体一致性。

上述顺序是设计建议，不构成对任何阶段的实施授权。

## 9. 消费者 inventory 与风险

本节记录本轮只读 inventory 结果，不代表相关文件已修改。主仓基线为 `main@49e3f33` 的已提交对象；客户端基线为 `aa4a9cf`。

### 主仓

| 消费者 | 当前读取/内容 | 影响与处理 |
|---|---|---|
| `tools/ble_p0/config_schema_check.py:148` | 读取 `network.status.mode`，并进入 `pass=all(checks)` | **强制同步项**；若不改，修复后该工具自身会 FAIL |
| `tools/review/cmd0215_stage3_v2..v9.py` | 读取 `net_mode` | 无需改 |
| `tools/review/c152_telemetry_rest.py` | Host harness 读取 `net_mode` | 无需改 |
| `tools/ble_p0/ble_rescue.py` | 读取 `config.get.network.net_mode` | 语义不同，无需改 |
| 其他 `device.status` 读取方（heap/stack/ble/partition） | 不读取 `.network.mode` | 无需改 |
| `tests/` | 未发现 `net_mode`/`mode` fixture 断言 | 实施时新增本设计 §5 所列覆盖 |
| `tools/ble_p0/results/` 历史 JSON | 原始响应中存在 `"mode":"sta"` | 历史证据，不得修改 |

### 客户端仓

| 消费者 | 当前读取/内容 | 影响与处理 |
|---|---|---|
| `utils/acceptance.js:917` | `st.mode`，用于诊断快照与文本 | 唯一代码消费者；不影响 PASS/FAIL，改读 `net_mode` |
| `utils/bmirror.js`、`pages/netcfg/netcfg.js`、`utils/netdiag.js` | 读取 `net_mode` / `config.network.net_mode` | 无需改 |
| `contract/v1/commands.json`（契约事实源） | 声明 `device.status.network.mode`；`network.status` 为 `net_mode` | 源文件需改；`device.status.network.mode` → `net_mode` |
| `contract/v1/data.js:631`（生成物） | 由 `commands.json` 生成的 `device.status.network.mode` | 仅证据位置，不手改；随生成工具刷新 |
| `contract/v1/data.js:701`（生成物） | `network.status.net_mode` | 无需改；重新生成后应保持 |
| 全部 `deviceStatus()` 调用点 | 只读取 `.ble` / `.heap` / `.stack` / `.partition` | 无 `.network` 读取，无需改 |

### 文档与汇总

- T4 §6.3 写 `network.status.mode`，需同步为 `net_mode`。
- `BLE命令协议规范.md` 仅提供 `network.status` 摘要、不列字段，无需因本次变更修改。
- 本次 inventory 识别到错误字段的代码消费者共 2 处：主仓 `config_schema_check.py`（门禁）和客户端 `acceptance.js`（仅诊断）；声明类不一致：主仓 Contract 1 处，客户端契约源 `commands.json` 1 处（`data.js` 为其生成物，不重复计为独立事实源）；协议文档 1 处（T4）。
- `device.status.network.mode` 在主仓和客户端均未发现代码消费者；仍须按 §4/§8 检查共享 builder 两条 wire 路径，不能把“无直接消费者”解释为可不验证。
- 客户端部署版本分布为 `UNKNOWN`，如上所述不构成本项目的旧版本兼容要求。

## 10. 非目标与状态

- 本设计不修改源码、Contract、测试、客户端或设备；本轮只读核对及文档落稿不构成实施。
- 三项评审关注点（§5 双字段判据、§7 协议版本、§9 消费者 inventory）已完成只读核对并形成上述设计决议；本次将决议写入文档，**正式设计评审通过状态仍待确认**。
- 文档保持 DRAFT / PENDING；主仓实施、客户端仓库修改、设备验证仍须分别取得明确授权。
- B0 保持原始 `FAIL`；阶段 B `STOP`；B5/B6 未批准。
- C15-2 `NOT_COVERED`；CMD-15 `TEST_PENDING`；历史 BUSY 未解释。
- `main@49e3f33` 未变。
