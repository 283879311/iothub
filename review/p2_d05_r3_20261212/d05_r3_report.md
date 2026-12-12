# D05-R3 Host 修复报告（失败证据与进程校验）

> 状态：IMPLEMENTED / TESTS_PASS / PENDING_REVIEW
> 范围：只修 D-05 Host 执行脚本与纯 Host 判定模块；不碰设备、串口、BLE、
> 固件、Adapter A/B/C、ping 参数或 pps 门槛。
> 未重跑设备负载；未构建；未执行 Git。

## 1. 结论

```text
D05_R3_FAILURE_SNAPSHOT = FIXED_PENDING_REVIEW
D05_R3_PROCESS_GUARD    = FIXED_PENDING_REVIEW
D05_R3_WINDOW_TIME      = FIXED_PENDING_REVIEW
D05_R3_CLEANUP_SUMMARY  = FIXED_PENDING_REVIEW
D05_R3_FIX1             = IMPLEMENTED / TESTS_PASS / PENDING_REVIEW
D05_R3_FIX2_B1               = REVIEW_PASS
D05_R3_FIX2_B2_LOGIC         = REVIEW_PASS
D05_R3_FIX2_B2_BASELINE      = REVIEW_PASS
D05_R3_FIX2                   = REVIEW_PASS
D05_R3_FIX2A                  = IMPLEMENTED / TESTS_PASS / PENDING_REVIEW
D05_R3_HOST_FIX               = REVIEW_PASS / CLOSED（FIX2）

D-05                    = FAIL_STOP / NOT_PASS（原结论不变）
D05_R2_PPS_REPLAY       = NOT_VERIFIABLE（原失败证据不变）
D05_LOAD_ROOT_CAUSE     = UNRESOLVED
PILOT_THRESHOLD         = NOT_FROZEN
P2_PILOT                = NOT_AUTHORIZED
FORMAL                  = NOT_AUTHORIZED
```

本修复只解决“失败窗口证据不完整/校验不足”，不把 74.54 pps 解释为设备或
网络问题，也不改变原失败结论。

## 2. 修复内容

### R3-01 每窗口立即持久化

`run_windows()` 在每个窗口判定后立即写：

```text
d05_window_01.json
d05_window_02.json
d05_window_03.json
```

成功、失败、`WINDOW_MISSING` 窗口都写；提前失败后剩余窗口也逐一写
`WINDOW_NOT_REACHED` 独立文件，不再只在汇总内存中补齐。

使用临时文件 + `os.replace` 原子替换；任一窗口文件写入失败都标记
`WINDOW_WRITE_FAILED` 并使最终汇总为 `FAIL`。

### R3-02 进程数量与统计一致性

每个窗口强制：

```text
processes 必须是 list，且恰好 2 个
每个进程 sent == 500
0 <= recv <= sent
loss_pct == (sent-recv)/sent*100（允许 0.001 显示舍入）
aggregate sent == 两个进程 sent 之和
aggregate recv == 两个进程 recv 之和
```

缺失、额外进程或聚合不一致均判失败。

### R3-03 窗口时间与 pps

- `BoundedLoadSession` 直接包住每次 `_run_window()`，在进入/退出窗口执行时
  记录明确的 `window_start_mono`/`window_end_mono`，不再从无标签时钟调用序列推断；
- `run_windows()` 只接受显式 `window_times`，每个窗口取对应边界；
- 记录 `window_start_mono`、`window_end_mono`、`window_elapsed_s`；
- pps 使用 `sent / (end_mono - start_mono)`，不把两个进程的 `elapsed_s`
  相加或取平均；
- `loss_pct`、`elapsed_s`、`window_start_mono`、`window_end_mono` 全部增加
  `math.isfinite()` 检查；NaN/Inf 直接判失败；
- 校验 `window.elapsed_s` 与起止时间一致；
- `partial` 必须存在且严格为布尔 `False`，缺失或 `True` 均失败。

### R3-03a NOT_RUN 与 BLE 清理兜底

- `window is None` 时写 `WINDOW_MISSING` 记录；
- 提前失败后的剩余窗口逐一写 `WINDOW_NOT_REACHED` 独立文件；
- 任一 `NOT_RUN`/剩余窗口写入失败同样标记 `WINDOW_WRITE_FAILED`；
- `finally` 中若 `Session` 未建立但 `BleakClient` 已连接，直接
  `client.disconnect()` 兜底，并把失败写入 `ble_close_error`。

### FIX2A：process loss 补算来源

`LoadSession` 的 process 记录不含 `loss_pct`；`BoundedLoadSession` 在
`sent > 0` 且 `0 <= recv <= sent` 时补算，并写入：

```text
loss_pct_source = DERIVED_FROM_SENT_RECV
```

策略层保留该来源；若原始 process 自带 loss，则标记 `LOAD_SESSION`。
`sent`/`recv` 不合法时不补算，交给策略层按 `PROCESS_RECV_RANGE` 等失败关闭。
补算不改变任何 pps 门槛或历史失败结论。

### B2 依赖基线（LoadSession）

本轮补齐测试实际依赖的源码快照：

```text
LoadSession.__module__ = ble_420ms_pilot2_runtime_load
LoadSession.__file__   = /home/tc/esp/workspace/iothub/tools/ble_pilot2/ble_420ms_pilot2_runtime_load.py
runtime_sha256         = 81ff14f8d05d1a0e24d786ca521b7bcd6abb528b04e51d1f549afe9b38fd3a39
snapshot               = sources/ble_420ms_pilot2_runtime_load.py
snapshot_sha256        = 81ff14f8d05d1a0e24d786ca521b7bcd6abb528b04e51d1f549afe9b38fd3a39
```

发布顺序事实：

```text
line 159: window = self._run_window()
line 168: stored = self._store.publish(window)
```

即父类工作线程先取得 `_run_window()` 返回值，再调用 `_store.publish(window)`；
`BoundedLoadSession._run_window()` 在返回前通过 `finally` 追加时间边界，因此
时间边界先于窗口发布可见。未修改 `LoadSession`。

### R3-04 失败汇总

`d05_load_windows.json` 始终生成：

- 等待超时窗口写 `status=NOT_RUN`、`failure_reason=WINDOW_MISSING`；
- 提前失败后的剩余窗口写 `status=NOT_RUN`、`failure_reason=WINDOW_NOT_REACHED`；
- 失败窗口保留 `status=FAIL`、`failure_reason`、`pps`、进程统计和时间；
- 汇总 `status` 只有在所有窗口 `PASS`、cleanup 无错误、BLE close 无错误、
  无运行错误时才为 `PASS`；
- cleanup 失败、BLE close 失败或运行错误都会使汇总为 `FAIL`。

### R3-05 清理结果

`d05_result.json` 和最终 `d05_load_windows.json` 记录：

```text
cleanup_errors
ble_close_error
run_error
```

避免清理失败被最终汇总误判为成功。

## 3. Fake Runtime 测试

```text
D-05 Host policy tests      18/18 PASS
Runner integration tests      2/2 PASS
```

覆盖：

- 窗口 1 pps=74.54 失败时仍保存完整窗口和进程统计；
- 窗口 2/3 明确记录 `NOT_RUN`；
- 进程数量不是 2 时失败；
- 聚合 sent/recv 与进程统计不一致时失败；
- `partial` 缺失或为 `True` 时失败；
- 进程 loss 与统计不一致时失败；
- 窗口缺失时记录 `WINDOW_MISSING`；
- cleanup 失败不能汇总为 PASS；
- BLE close 失败不能汇总为 PASS；
- run_error 不能汇总为 PASS；
- 窗口记录写入失败时最终结果为 `FAIL`（`WINDOW_WRITE_FAILED`），不会因统计通过而忽略落盘失败；
- `loss_pct`/`elapsed_s`/起止时间为 NaN 时拒绝；
- `NOT_RUN` 记录写入失败标记 `WINDOW_WRITE_FAILED`；
- 窗口起止时间缺失时拒绝（`WINDOW_TIME_MISSING`）；
- process 缺少 loss 时由 sent/recv 补算并标记来源；
- process recv 越界时不补算，窗口失败关闭；
- `BoundedLoadSession` 在正常/异常路径都记录明确窗口起止时间；
- 实际 `start → _run_window → wait_next_window → run_windows` 工作线程交接；
- `LoadSession` 源码快照哈希与运行时导入模块一致，并记录发布顺序源码行；
- 多窗口结果与窗口时间边界一一对应，且无“窗口已取到但时间未追加”的竞态；
- 原子写入后无残留 `.tmp`。

## 4. 未做

- 未连接设备、未扫描/连接 BLE、未执行 ping；
- 未修改 `ping` 参数、`LoadSession`、Adapter A/B/C；
- 未降低 95 pps 下限；
- 未修改固件/Host 产品代码；
- 未重跑 45 项测试或 C600；
- 未构建、未烧录；
- 未执行 Git。

## 5. 残余

- 74.54 pps 的根因仍为 `UNRESOLVED`；本轮只修证据采集，不能补出 r2 缺失的
  原始窗口统计；
- 若要定位根因，需要另行授权的 Host 侧 ping 路径排查或新的设备负载尝试；
- D-05 仍为 `FAIL_STOP / NOT_PASS`；
- D-07-B、Pilot、阈值冻结、Formal 均未授权。

## 6. 当前状态

```text
D05_R3_FIX1             = IMPLEMENTED / TESTS_PASS / PENDING_REVIEW
D05_R3_FIX2_B1               = REVIEW_PASS
D05_R3_FIX2_B2_LOGIC         = REVIEW_PASS
D05_R3_FIX2_B2_BASELINE      = REVIEW_PASS
D05_R3_FIX2                   = REVIEW_PASS
D05_R3_FIX2A                  = IMPLEMENTED / TESTS_PASS / PENDING_REVIEW
D05_R3_HOST_FIX               = REVIEW_PASS / CLOSED（FIX2）
D-05                    = FAIL_STOP / NOT_PASS
D05_PLAN                = REVIEW_PASS
D-04                    = PASS_WITH_INFERENCE / CLOSED
D-07-A                  = PENDING_REVIEW（D-05 前置标注）
D-07-B                  = NOT_AUTHORIZED
P2_PILOT                = NOT_AUTHORIZED
PILOT_THRESHOLD         = NOT_FROZEN
FORMAL                  = NOT_AUTHORIZED
SERIAL_OPEN             = NONE
CONFIG_WRITE            = NONE
GIT                     = NONE
```
