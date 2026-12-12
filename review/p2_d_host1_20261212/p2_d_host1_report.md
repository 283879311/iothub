# P2-D-HOST1 报告（Manifest builder + Pilot runner）

> 状态：H3 收敛已提交 / TESTS_PASS / PENDING_REVIEW
> 范围：纯 Host 的 manifest 证据组装、Pilot 执行链和 Fake Runtime 测试。
> 未修改 A/B/C 已通过模块；未接触设备、串口、BLE；未构建、未烧录；
> Git 仅用于证据分支上传。
> 本批对应 D-02（manifest）与 D-03（Pilot runner）的 Host 实现。

## 1. 交付物

```text
ble_420ms_pilot2_manifest.py            151 行
ble_420ms_pilot2_pilot.py               221 行
test_ble_420ms_pilot2_manifest.py       171 行
test_ble_420ms_pilot2_pilot.py          268 行
sources/                                10 个输入模块快照
support/                                C Fake Runtime 测试支持
DEPENDENCIES.md
SHA256SUMS
p2_d_host1_manifest.log
p2_d_host1_pilot.log
p2_d_host1_replay.log
```

## 2. Manifest builder

- 覆盖 policy 定义的 29 个必填字段，并校验字符串/整数/布尔/list/dict-or-null 类型；
- canonical JSON：UTF-8、键排序、紧凑分隔符、浮点最多 3 位、禁止 NaN/Inf；
- `manifest_sha256` 对排除自身字段后的 canonical bytes 计算；
- 写入后 `verify_manifest()` 可复算；
- `harness_sha256()` 对规范化 `(relative_name, path)` 排序后计算 bundle hash；拒绝 POSIX 绝对路径、Windows drive prefix（`C:/...`、`C:relative`）、反斜杠、`..` 逃逸、重复规范化名称；
- `sha256_file()` / `hash_if_file()` 用于 serial/ping/host BlueZ 证据。

## 3. Pilot runner

`PilotRunner(runtime, PilotRunConfig, clock)`：

1. 用 RuntimeBundle 的 serial/ble/load/wifi 构造已冻结的 orchestrator；
2. 执行完整 `orchestrator.run()`；
3. 写证据：
   - `ping_evidence.json`：`result["load_windows"]`；
   - `latency_samples.jsonl`：原始延迟样本；
   - `manifest.json` + 自校验哈希；
4. 计算 `serial_sha256`、`host_bluez_sha256`、`script_sha256`；
5. 用 `pilot_verdict()` 生成 runner 判决，但：
   - `threshold_frozen` 来自配置，默认 false；
   - `pilot_authorized` 固定 false，runner 不授权 Pilot；
6. manifest 不完整、哈希为空或自校验失败时：
   - `manifest_ok=false`；
   - `runner_status=EVIDENCE_INCOMPLETE`；
7. Orchestrator final 或 cleanup 非 PASS 时，`runner_status=FAIL`；
   `pilot_verdict` 不得保留 PASS。

说明：B LoadSession 不保留原始 ping stdout，`ping_sha256` 固定为
`ping_evidence.json`（窗口证据）哈希，而不是原始 ping 文本；该差异在
报告中明确记录。

## 4. 测试

```text
Manifest builder  12/12 PASS（H3 修复后重跑）
Pilot runner       7/7 PASS（H3 未改动 runner，沿用前次结果）
H3 delta replay    12/12 PASS（仅 manifest，独立快照目录）
```

Pilot runner 覆盖：

```text
600 命令成功 → manifest 完整、29 字段、哈希可复算、runner PASS
SERIAL_ARM_FAILED → EVIDENCE_INCOMPLETE、commands=0、非 PASS
COMMAND_ERROR → ABNORMAL、非 PASS
COMMAND_TIMEOUT → INVALID、非 PASS
LOAD_WORKER_JOIN_TIMEOUT → cleanup FAIL、非 PASS、store 未冻结
primary PASS + cleanup FAIL → runner FAIL、pilot_verdict FAIL
serial 证据缺失 → manifest_ok=false、EVIDENCE_INCOMPLETE、非 PASS
```

Manifest 覆盖：写入/复算、篡改拒绝、缺字段/类型拒绝、canonical 稳定与
3 位浮点、NaN 拒绝、hash 排除自身、harness 排序/内容敏感、POSIX/Windows
路径拒绝、规范化重复拒绝，以及合法相对路径与内部 `a/../b` 归一。

### H3 收敛

`_normalize_harness_name()` 在 POSIX 检查后新增：首字符为字母且第二字符为
`:` 时拒绝。覆盖：

```text
C:/outside/harness.py   -> rejected
C:relative.py           -> rejected
z:/outside/harness.py   -> rejected
a/../b.py == b.py       -> accepted
dir/b.py                -> accepted
```

## 5. 残余

- `pilot_verdict` 仍使用计算出的 p99 limit；`PILOT_THRESHOLD` 未冻结，
  `pilot_authorized=false`。
- 真实 transport/设备链路仍未执行；D-01（bleak）、D-04..D-09 仍 OPEN。
- `ping_sha256` 为窗口证据哈希，不是原始 ping stdout。
- 本批不修改 A/B/C；C 的 600 命令测试未重跑。
- H3 增量仅重跑 manifest 测试，未重跑 Pilot runner 的 600 命令 Fake Runtime
  测试；runner 代码和测试均未改动，`p2_d_host1_pilot.log` 为前次 7/7 记录。

## 6. 状态

```text
P2_ADAPTER_A/B/C       = REVIEW_PASS

D-02 manifest           = H3_FIXED / PENDING_REVIEW
D-03 Pilot runner       = REVIEW_PASS
D-01 bleak              = OPEN
D-04..D-09              = OPEN

P2_D_HOST1              = PARTIAL_REVIEW_PASS
H1 / H2 / H4 / H5       = REVIEW_PASS
H3                      = H3_FIXED / PENDING_REVIEW

P2_ADAPTER_D            = REVIEW_COMPLETE / EXECUTION_CONDITIONS_NOT_READY
P2_PILOT                = NOT_AUTHORIZED
PILOT_THRESHOLD         = NOT_FROZEN
FORMAL                  = NOT_AUTHORIZED

DEVICE / SERIAL / BLE   = NOT_AUTHORIZED
BUILD / FLASH           = NOT_AUTHORIZED
GIT                     = 仅证据分支上传（不合并 main）
EVIDENCE UPLOAD         = evidence/p2-d-host1-20261212
```
