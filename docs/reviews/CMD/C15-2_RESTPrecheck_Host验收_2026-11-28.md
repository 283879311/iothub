# C15-2 REST precheck 与 cadence 门禁 Host 验收（2026-11-28）

> 文档状态：CURRENT（Host 级验收记录，rev5）。
> 结果等级：`HOST_VERIFIED`，仅限 Host 测试；**不含**真实 REST、BLE 或设备运行。
> 基线：`feat/c152-preflight-only-20261128 @ 556b776`（rev4 118/118，保留）。
> 实现分支：`feat/c152-rest-precheck-20261128 @ b7b5761`（代码 `112db9d`；文档 `b7b5761`）。

## 1. 本轮修订

| # | 修订 | 结果 |
|---|---|---|
| 1 | 新增独立只读 `c152_rest_precheck.py`：15 min telemetry 连续性、逐键 offset | 完成 |
| 2 | `TbRestObserver` 新增 `fetch_auth_user()` / `probe_tenant_devices()` | 完成 |
| 3 | `--preflight-only` 增加 cadence 门禁（`n≥6`、`max_gap≤30 s`、`age≤30 s`） | 完成 |
| 4 | 阶段 B 计划 P7a/P7b 拆分、B6 命令与阈值、P11/P12 定义 | 完成 |

## 2. REST precheck

`tools/review/c152_rest_precheck.py`（只读，无 BLE/MQTT）：

- 接口：`POST /api/auth/login`；`GET /api/auth/user`、`GET /api/tenant/devices?pageSize=1&page=0`（期望 403）、`GET /api/device/{uuid}`、`GET .../values/timeseries`。
- 不写 TB、不建 MQTT 会话、不自动重试；密码/JWT/Authorization header/完整认证响应不写入结果。
- P11 指标（逐 key）：`n`、`head_gap_s`、`tail_age_s`、`max_gap_s`、`coverage_ratio`；`enough` 与 `continuity` 分开报告。
- P12：`offset_s = host_wall - latest_ts`，逐 key；`abs ≤ 30 s`；注明基于最新样本、含采样延迟，不是漂移标定。
- 判定：authority 非 `CUSTOMER_USER` → `STOP/precheck_authority`；tenant 返回 200 → `STOP/account_scope_unexpected`；样本不足/连续性/offset → `FAIL/precheck_*`；观测失败 → `STOP/observer_*`。

独立测试（`test_c152_rest_precheck.py`，17 项）：PASS、样本不足、gap、head gap、tail age、coverage、offset、authority、tenant 200/429、401、404、名称/UUID 错配、token 不泄漏、无重试。

## 3. preflight cadence 门禁

`--preflight-only` 结果新增 `preflight.cadence_errors`；阈值：

- 每键 `n ≥ 6`（120 s 窗口）
- `max_gap_s ≤ 30`
- 最新样本 `age_s ≤ 30`

任一不满足 → `FAIL/preflight_cadence`，且 `write_count=0`、无 `network.tryconnect`。阈值为本 harness 验收值，不是固件/TB 保证。

新增测试（`test_c152_preflight.py` +2、`test_c152_policy.py` +3）：gap 超限、样本不足、`preflight_cadence_errors` 的 n/gap/age 分支。

## 4. P7a/P7b 与负向测试映射

| 计划项 | Host 测试 | 证明 |
|---|---|---|
| P7a 正常绑定 | `test_pass_is_zero_write`、`test_pass_and_metrics` | UUID/name 一致时通过 |
| B1 UUID 404 | `test_uuid_404_is_observer_not_found`、`test_device_not_found` | `STOP/observer_not_found`，`write_count=0` |
| B2 名称错配 | `test_name_mismatch`、`test_name_mismatch_blocks_write` | `STOP/observer_identity_mismatch`，`write_count=0` |
| 负向不冒充正常绑定 | 上述测试断言 verdict 为 `STOP`，非 `PASS` | 负向结果不能解释为绑定通过 |

## 5. 全量 Host 与独立复验

| 项 | 结果 |
|---|---|
| 全量 Host | **142/142 PASS** |
| 增量 | rev4 118 → rev5 142（+17 precheck、+2 observer、+2 cadence、+3 policy） |
| 干净 worktree | 从 `b7b5761` detached 检出，142 tests OK、py_compile 通过 |
| `main/`、`contract/`、`CMakeLists.txt` | `git diff --name-only 8d7c430 b7b5761 -- main contract CMakeLists.txt` 为空 |
| MQTT/paho 扫描 | 新模块无 paho/MQTT 引用（仅注释声明“no MQTT”） |
| 凭据/JWT 扫描 | 无 customerC/ApiKey/主机名/密码字面量 |
| 自动重试扫描 | precheck 无重试循环；测试断言 series 调用 1 次 |

证据：`/tmp/c152_stage_a_rest_precheck.log`，SHA256 `da088d4095b47d26c8baf034a4702819f4c2a45af46ce52d06280a3468f90257`。

## 6. 文件哈希

| 文件 | SHA256 |
|---|---|
| `tools/review/c152_rest_precheck.py` | `ff3a86c038f8e9d845e34328c262319a2936e33cc6d797e06af44335f483bb09` |
| `tools/review/c152_rest_observer.py` | `0e391430a5931bb1f7d17db1fee528b8eccee57fd5672b4b0e46c1e059e7e4c6` |
| `tools/review/c152_policy.py` | `3f54aab7d1012d16b1b93c8dc02824e1f2aee2afd57a5dc174f3a6c20bb8b6f3` |
| `tools/review/c152_telemetry_rest.py` | `74b86400a2d5a793a38e0d963ec7adb7a58bbac21e2f5d36539a04a26d9fd898` |
| `tests/c152_policy/test_c152_rest_precheck.py` | `519eab7e623d3a9d4bc679c7de26c63fd980367d91a12487e0b67fa053519eff` |
| `tests/c152_policy/test_c152_preflight.py` | `3974d5aee589a80a9f1ca1799972dd1367201ddb03a8e9ad507a0dfe8d4e9bbc` |
| 阶段 B 计划 | `acc5a2309b86acc749593af8f05fcf207209a207db7feeb67ca8b5958ca3b66f` |

## 7. 状态与边界

- 未连接 BLE、未查询真实 TB、未使用客户凭据、未烧录、未修改设备配置、未运行 `network.tryconnect`。
- 阶段 B 计划仍 `PENDING`，不是授权；B0–B6 尚未执行。
- `main@49e3f33` 冻结；`3a244ba`、`df42e18`、`556b776` 保留。
- C15-2 `NOT_COVERED`；CMD-15 `TEST_PENDING`；历史 BUSY 未解释。
- rev5 Host PASS 只证明 Host 判据与只读预检脚本，不代表 C15-2 设备验收通过。
