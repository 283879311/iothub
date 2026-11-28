# C15-2 network.status 字段统一设计评审（2026-11-29）

> 文档状态：CURRENT（正式设计评审结论，限 2026-11-29 时点；不代表实施授权）。
> 评审输入：设计 `4313a7d`；事实记录 `fddc639`、修复评估 `5af5e7a`、客户端核查 `0dfe6ce`；Contract 基线 `4e362b8`；设备事实 `main@49e3f33` 与 B0 `FAIL/status_inconsistent`。
> 总体结论：**PASS（仅设计评审）**。R1–R6 全部通过；主仓实施、客户端实施、设备验证三层授权均未授予。

## 1. 评审方法与输入

- 只读核对已提交对象；未使用共享工作区中其他会话的未提交 Contract 修改。
- 未连接设备、未查询 ThingsBoard、未执行 B0–B6、未发送 `network.tryconnect`。
- 设计输入 `4313a7d` 冻结，本记录不修改该提交，不向其追加提交。

| 输入 | 内容 |
|---|---|
| 设计文档 | `4313a7d`（单字段 `net_mode`，DRAFT/PENDING） |
| 字段不一致记录 | `fddc639` |
| 修复评估（含 A–D 选项） | `5af5e7a` |
| 客户端消费者核查 | `0dfe6ce` |
| Contract | `4e362b8` 的 `contract/v1/commands.json` |
| 设备事实 | `main@49e3f33`；B0 `FAIL/status_inconsistent`，`write_count=0` |

## 2. 逐项结论

| 项 | 结论 | 依据 |
|---|---|---|
| R1 协议字段 | **PASS** | `network.status.data.net_mode` 自 Contract 首版 `54e321a` 即声明；固件 `mode` 从未符合契约；新开发项目无存量设备，不需要兼容字段或双字段过渡 |
| R2 版本语义 | **PASS** | Contract 自 `54e321a` 引入即为 `1.1-draft`，历史中未发现已发布/冻结的 `1.0` Contract；wire `version:"1.0"` 是 envelope 版本；`states.json` minor 条款仅作用于 `got_ip_semantics`；仓库无通用 SemVer 规则文档 |
| R3 共享 builder | **PASS** | `app_cmd_build_network_status()`（`main/cmd.c:1149`）为 static；仅两个调用点：`:1547` 由 `device.status` 嵌套为 `network`，`:2463` 直接作为 `network.status` 响应；`mode` 只在 builder `:1239` 产生 |
| R4 Host 判据 | **PASS** | 现行 `c152_policy.py:299`（`0d790b3`）只断言 `net_mode=="sta"`，无 `mode` 不存在检查；设计 §5 的字段集合断言是必要增量 |
| R5 客户端生成链 | **PASS** | `data.js` 由 `tools/gen_contract_data.js` 从四个 JSON 确定性生成，文件头声明禁止手改；生成器无字段硬编码；`commands.json`（11-21）比 `data.js`（11-10）新，最小差异门禁必要 |
| R6 非目标 | **PASS** | §3 已排除 `config.get.network.net_mode`、`config.set` 的 `mode` 别名、`network.scan`、`bluetooth`、客户端其他陈旧声明及历史证据 |

## 3. 四项决议

1. **批准单字段 `net_mode`**：`network.status` 与 `device.status.network` 统一声明并输出 `net_mode`；`mode` 定性为实现错误字段，不保留兼容。wire `version:"1.0"` 不变，`contract_version` 保持 `1.1-draft`，不升 minor；定性为未冻结 draft 内的实现缺陷与声明一致性修正，不表述为已完成通用 SemVer 流程。
2. **确认共享 builder 边界**：仅替换 builder 内 `mode`→`net_mode`；`device.status.network` 的嵌套封装及其余字段（`cfg_state`、`trial`、`persistent_*` 等）不动；`network.status` 直接返回 builder 结果。实施验收分别检查两条 wire 路径；Host 严格断言只加在 `network.status`，因两路径共用 builder，双字段或仅 `mode` 的残留必然被捕获。
3. **批准客户端生成链与最小差异门禁**：`commands.json` 是事实源；`gen_contract_data.js` 不改生成逻辑；`data.js` 只重新生成、不手改；生成差异按 §6 五条门禁处理。
4. **确认非目标完整**：阶段 3 的 M4“Contract 声明与实际一致”限定为 `net_mode` 字段，不要求整个字段集合重对齐；其他既存漂移不纳入本次。

## 4. 实施约束（评审通过后的强制口径）

- 主仓 M4 只要求 `net_mode` 字段一致，不要求整个 `network.status` 字段集合重对齐。
- Host 对 `network.status` 断言：`net_mode` 必须存在且为 string；`mode` 必须不存在；`mode` 出现即 FAIL，不做回退或择一。
- 两条 wire 路径分别验证，但不修改 `device.status` 外层封装及其他字段。
- 客户端生成物只允许通过 `tools/gen_contract_data.js` 更新；出现与本次无关的生成差异即暂停，不手改生成物掩盖。
- O1 的 `bluetooth` / `password_set` 等字段漂移独立跟踪，不顺手修复。
- O2 的客户端契约测试可用性在客户端实施阶段确认。
- O3 的旧 B0 `FAIL` 与历史 BUSY 结论永久保留，不因新版本测试而改判。

## 5. 非阻塞遗留项

| 项 | 内容 | 处理阶段 |
|---|---|---|
| O1 | `network.status` Contract 与 wire 的 `bluetooth`、`password_set` 等字段集漂移先于本设计存在 | 独立遗留项，不纳入本次；不得被“顺手对齐” |
| O2 | 客户端 `aa4a9cf` 工作区不存在生成器注释所称的 `_verify/contract-selftest.js` | 客户端实施阶段确认可用测试；无测试则记 `NOT_COVERED`，不得手改 `data.js` |
| O3 | B0 旧 `FAIL/status_inconsistent` 是旧固件真实证据；历史 BUSY 未解释 | 新固件验证只证明新版本行为；旧记录不改判，BUSY 结论不变 |

上述遗留项不影响本次设计评审结论。

## 6. 授权状态

| 阶段 | 状态 |
|---|---|
| 正式设计评审 | **PASS**（仅设计评审） |
| 评审结论固化 | 本记录（独立 docs-only 变更） |
| 主仓实施 | **未授予** |
| 客户端实施 | **未授予**（另一仓库，独立授权） |
| 设备验证 | **未授予** |
| 最终验收 | 尚不具备条件 |

评审通过不等于实施放行；各阶段授权分别签发，不互相推导。

## 7. 状态与边界

- 设计输入 `4313a7d` 冻结，本记录不修改该提交。
- `main@49e3f33` 未变；共享工作区 `a904de9` 及 10 项未提交改动保留；客户端 `aa4a9cf` 未操作。
- B0 保持 `FAIL`；阶段 B `STOP`；B5/B6 未批准。
- C15-2 `NOT_COVERED`；CMD-15 `TEST_PENDING`；历史 BUSY 未解释。
- 本记录不修改源码、Contract、Host、客户端、测试或设备。
