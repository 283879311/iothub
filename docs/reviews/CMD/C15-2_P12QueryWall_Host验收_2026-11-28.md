# C15-2 P12 query_wall 修正 Host 验收（2026-11-28）

> 文档状态：CURRENT（Host 级验收记录，rev6）。
> 结果等级：`HOST_VERIFIED`，仅限 REST precheck 的 P12 时点修正与 Host 测试；**不含**真实 REST、BLE 或设备运行。
> 基线：`feat/c152-rest-precheck-20261128 @ 25a775c`（rev5 142/142，保留）。
> 实现分支：`feat/c152-p12-query-wall-20261128 @ ec19d42`（代码 `55ebae9`）。

## 1. 问题与修正

rev5 在 `run_precheck()` 开始时采集 `now`，随后才执行登录、authority、tenant、device 查询；但文档定义 `offset_s = host_wall_at_query - latest_ts`。多次网络请求会使窗口结束时间、`tail_age_s`、`offset_s` 与 timeseries 查询时点不一致。

rev6 修正：

- 保留 `started_at` 仅用于记录预检启动时间；
- 在登录、authority、tenant、device 核验全部完成后，**紧贴 `fetch_series()` 调用前**采集 `query_wall`；
- 用同一个 `query_wall` 计算 `startTs/endTs`、`window_start/end`、`head_gap_s`、`tail_age_s`、`coverage_ratio`、`offset_s`；
- 返回样本再按 `[window_start, window_end]` 做客户端过滤（`policy.filter_window`），窗口外样本不影响覆盖率；
- 结果新增 `timing.precheck_started/query_wall/pre_query_elapsed_s/window_start/window_end`。

## 2. 测试

新增 3 项：

| 场景 | 期望 |
|---|---|
| 登录/身份查询期间时钟推进 100 s | `query_wall` 为第二次取时（`NOW+200`），`pre_query_elapsed_s=100`，offset 仍约 5 s，`PASS` |
| 序列中混入窗口外样本（早于窗口、晚于 query） | 客户端过滤后 `n` 不变（90），`PASS` |
| `policy.filter_window` 边界 | 仅保留 `[w0, w1]` 内样本 |

前两项在 rev5 实现上会失败：rev5 用预检启动时间，推进后的样本会被判 `tail_age_exceeded`，或窗口外样本改变 `n`。

## 3. 全量与独立复验

| 项 | 结果 |
|---|---|
| 全量 Host | **145/145 PASS**（rev5 142 + 3） |
| 干净 worktree | 从 `ec19d42` detached 检出，145 tests OK、py_compile 通过 |
| `main/`、`contract/`、`CMakeLists.txt` | `git diff --name-only 8d7c430 ec19d42 -- main contract CMakeLists.txt` 为空 |
| 证据 | `/tmp/c152_stage_a_p12.log`，SHA256 `15645dd33f416d6a86ab22745c4fdef39fc8ac5d452723ef953097286cbb9c2f` |

## 4. 文件哈希

| 文件 | SHA256 |
|---|---|
| `tools/review/c152_rest_precheck.py` | `f33045d04b6bdfa79b2ab5d623e5fc967244bbe8b7f29e4d6e2a44131e71e5d5` |
| `tools/review/c152_policy.py` | `9486e16e51a1e61de2517fc1725c3a14dfc9e6cdc3cbbe2a7014f025dea26697` |
| `tests/c152_policy/test_c152_rest_precheck.py` | `b38deed6c2d31034e745d2f7ca48b20b413acd583f9b7f2b5985f93645a90a7d` |
| 阶段 B 计划 | `397b85de34bf5955093ed3183ba39dea3d074a5722bc85bddc7b2c282cc4fb08` |

## 5. 状态与边界

- 未连接 BLE、未查询真实 TB、未使用客户凭据、未烧录、未运行 `network.tryconnect`。
- 阶段 B 计划仍 `PENDING`，不是授权；B0–B6 未执行。
- `main@49e3f33` 冻结；`3a244ba`、`df42e18`、`556b776`、`25a775c` 保留。
- C15-2 `NOT_COVERED`；CMD-15 `TEST_PENDING`；历史 BUSY 未解释。
- `query_wall` 仍是基于最新 telemetry 样本的 offset 估计，含采样延迟，不是时钟漂移标定。
- rev6 Host PASS 只证明 P12 时点与 Host 判据，不代表 C15-2 设备验收通过。
