# C15-2 preflight-only 零写路径 Host 验收（2026-11-28）

> 文档状态：CURRENT（Host 级验收记录，rev4）。
> 结果等级：`HOST_VERIFIED`，仅限 preflight-only 路径与 Host 测试；**不含**真实 REST、BLE 或设备运行。
> 基线：`feat/c152-telemetry-rest-observer-20261128 @ 3a244ba`（rev3 108/108，保留）。
> 实现分支：`feat/c152-preflight-only-20261128 @ c7e705e`（代码 `86a4cda`；计划文档 `c7e705e`）。

## 1. 目的

阶段 B 计划中 B0–B4、B6 必须是零写；原 harness 只有“预检后继续写”的单一路径，无法从结构上证明零写。本次新增 `--preflight-only`，并补齐零写断言与负向测试。

## 2. 实现

- `run_preflight()`：
  - BLE 身份门 → 就绪门禁 → REST 登录/设备身份（UUID/name）→ 基线 → `network.status`/attributes 只读；
  - **不调用** `network.tryconnect`；
  - 结果：`mode=preflight_only`、`write_count=0`；通过时 `verdict=PASS`、`reason=preflight_ok`；
  - 该 `PASS` 只表示预检通过，不是 C15-2 PASS。
- `run_case()`：结果新增 `mode=full`、`write_count=1`（唯一一次写尝试）；其余判据不变。
- CLI：新增 `--preflight-only`；仅 full 模式要求 `--ssid`。
- 计划文档：B0–B4/B6 零写、B5 单次写；B1 UUID 404 与 B2 名称错配拆开；账号权限表述收紧。

| 文件 | 变化 | SHA256 |
|---|---|---|
| `tools/review/c152_telemetry_rest.py` | `run_preflight` + `--preflight-only` + `write_count`（519 行） | `8e93995731e063adc400b4a8d0f3b18adddbc475f7e462893e4203870c714274` |
| `tests/c152_policy/test_c152_preflight.py` | 10 项零写/负向测试 | `35b260d783dc5cb1960d60922b34f284fc96a246f971d0ebc76d057d2f019078` |
| 阶段 B 计划 | B0–B6 顺序、UUID 404/名称错配拆分、权限表述 | `c0b7a0d1f7ad60be0ff7ada0e55ecbd7f2bca84c8ceb58fe2558d661464c2a31` |

## 3. Host 测试

| 场景 | 期望 |
|---|---|
| preflight 正路径 | `PASS/preflight_ok`；`mode=preflight_only`；`write_count=0`；无 `network.tryconnect` |
| BLE 身份不符 | `STOP/identity`；observer 未启动；0 写 |
| 就绪门禁失败 | `STOP/readiness`；0 写 |
| REST 名称错配 | `STOP/observer_identity_mismatch`；0 写 |
| REST UUID 404 | `STOP/observer_not_found`；0 写 |
| REST 认证失败 | `STOP/observer_auth`；0 写 |
| 基线缺失 | `NOT_COVERED/baseline_missing_*`；0 写 |
| BLE 状态不一致 | `FAIL/status_inconsistent`；0 写 |
| attributes 缺失 | `FAIL/attributes_inconsistent`；0 写 |
| full 模式 | `write_count=1`；既有 C15-2 判据不变 |

## 4. 阶段 A 独立复验

在从 `c7e705e` 检出的干净 detached worktree 执行：

| 命令 | 结果 |
|---|---|
| `git rev-parse HEAD` | `c7e705e0f673b1be7e752ee09dce9700ec489f4d` |
| `git status --short` | 空（clean tree） |
| `make -C tests/c152_policy run` | **Ran 118 tests, OK** |
| `python3 -m py_compile tools/review/*.py tests/c152_policy/*.py` | 通过 |
| `git diff --name-only 8d7c430 c7e705e -- main contract CMakeLists.txt` | 空（无生产/契约变更） |

证据：`/tmp/c152_stage_a_preflight.log`，SHA256 `49b6b4ac63c23c07680e7e4f2f417b539dd28a1fe08f258b070411dd4fcd1cd8`。

## 5. 与历史状态的关系

| 版本 | 提交 | Host 结果 | 说明 |
|---|---|---|---|
| rev1 | `caeb92e` | 87/87 | 首轮 MQTT→REST 改造 |
| rev2 | `11727a3` | 104/104 | 每键基线、REST 身份绑定 |
| rev3 | `3a244ba` | 108/108 | `t_write` 写前下界 |
| rev4 | `c7e705e` | **118/118** | preflight-only 零写路径 + 计划修订 |

rev4 的新增测试全部围绕零写与负向分支；rev1–rev3 的结果保留为历史状态，不能替代本轮整体运行。

## 6. 状态与边界

- 未连接设备、未查询 TB、未使用客户凭据、未烧录、未修改设备配置。
- 阶段 B 计划仍为 `PENDING`，**不是授权**；B0–B6 尚未执行。
- `main@49e3f33` 未动；`3a244ba`、`df42e18` 与历史证据保留。
- C15-2 仍 `NOT_COVERED`；CMD-15 仍 `TEST_PENDING`；历史 BUSY 未解释。
- rev4 Host PASS 只证明零写路径与 Host 判据，不代表 C15-2 设备验收通过。
