# D-05 短时负载执行报告 r3（FAIL_STOP：窗口 1 负载不足）

> 状态：D05_OVERALL = FAIL_STOP / LOAD_INFEASIBLE
> 原因：窗口 1 实际 pps=74.70，低于 95–105 下限；按方案停止。
> 未修改配置、未打开串口、未执行 600 命令 Pilot。

## 1. 执行结果

```text
USB 重新枚举             = one CH340
BLE 扫描                 = 1 个 IotHub 目标
BLE connect              = 1 次
device.info              = PASS
device_id                = IotHub-65D8
firmware                 = 1.3-087317a8-dirty
build_sha                = dabde5c16
auth.login               = PASS（默认凭据，未记录 token/口令）
network.status           = PASS
SSID 校验                = PASS（.local 第二条长期在线 SSID）
target IP                = 已取得（仅记录 SHA256）
Window 1                 = FAIL，pps=74.70
Window 2/3               = NOT_RUN
device.status            = NOT_RUN
BLE disconnect           = DONE
CONFIG_READ/WRITE        = NONE
SERIAL_OPEN              = NONE
```

## 2. 窗口 1 数据

```text
sent              = 1000
recv              = 643
window_elapsed_s  = 13.386519
pps               = 74.70

process A: sent=500 recv=319 loss=36.2%
process B: sent=500 recv=324 loss=35.2%
```

窗口 1 的 `status=FAIL`，`failure_reason` 包含：

```text
PROCESS_LOSS_NONFINITE
PPS_OUT_OF_RANGE
```

说明：当前 `LoadSession` 的 process 记录不直接提供 `loss_pct`；本次执行时
策略层把缺失值归为 `PROCESS_LOSS_NONFINITE`，但同时已用 sent/recv 计算并
保留实际 loss。即使忽略该分类问题，实际 `pps=74.70 < 95` 仍使窗口失败。
未因此重跑或修改本次结论。FIX2A 已补充 `loss_pct_source=DERIVED_FROM_SENT_RECV`
并在 `sent/recv` 越界时拒绝补算；该修正未用于本次设备执行。

Host 侧已在 `BoundedLoadSession` 中补充：当 process 缺少 `loss_pct` 时，
由 `sent`/`recv` 计算并写入；该修正尚未用于本次设备执行。

## 3. 判定

```text
D05_IDENTITY_MATCH       = PASS
D05_BLE_CONNECTION       = PASS
D05_TARGET_IP            = PASS（SSID 匹配）
D05_WINDOW_SEQUENCE      = FAIL_STOP（窗口 1 未达标）
D05_PPS_RANGE            = FAIL（74.70 < 95）
D05_BLE_COMMAND_PATH     = NOT_RUN
D05_EVIDENCE_COMPLETE    = PARTIAL（窗口 1 完整；2/3 NOT_RUN）
D05_OVERALL              = FAIL_STOP / NOT_PASS

D05_P99                  = NOT_COMPUTED
PILOT_THRESHOLD          = NOT_FROZEN
FORMAL                   = NOT_AUTHORIZED
```

## 4. 证据

```text
d05_run_used.py          本次实际执行的 Runner 脚本快照
d05_window_policy_used.py 本次实际执行的窗口判定快照
d05_exec.log             安全摘要日志
d05_device_info.json     device.info 响应
d05_network_status.json  脱敏后的 network.status
d05_result.json          执行状态与窗口汇总
d05_window_01.json       失败窗口完整记录
d05_window_02.json       WINDOW_NOT_REACHED
d05_window_03.json       WINDOW_NOT_REACHED
d05_load_windows.json    汇总
```

没有保存 BLE 原始帧、token、口令、SSID 明文、IP 或 MAC。

## 5. 当前状态

```text
D-05                    = FAIL_STOP / NOT_PASS
D05_R3_FIX2A            = IMPLEMENTED / TESTS_PASS / PENDING_REVIEW（loss 补算）
D05_R3_FIX2             = REVIEW_PASS（Host 工具）
D05_LOAD_ROOT_CAUSE     = UNRESOLVED
D05_R2_PPS_REPLAY       = NOT_VERIFIABLE

PILOT_THRESHOLD         = NOT_FROZEN
P2_PILOT                = NOT_AUTHORIZED
FORMAL                  = NOT_AUTHORIZED
SERIAL_OPEN             = NONE
CONFIG_WRITE            = NONE
GIT                     = NONE
```
