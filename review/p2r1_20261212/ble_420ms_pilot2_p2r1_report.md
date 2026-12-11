# P2-R1 修复报告（纯 Host）

> 状态：HOST_IMPLEMENTED / TESTS_PASS / PENDING_REVIEW
> 授权范围：仅 orchestrator R1-01～R1-06 修正与纯 Host 测试。
> 未实现 Runtime Adapter；未连接设备、未打开串口、未调用 BLE、未构建、未烧录、
> 未做 Git 操作；仓库与设备状态未改变。
> 依据：v1.2 执行补充 `870289f8…78df2f6`；v1.1 `03f5529b…3ada79`。

## 1. 文件与哈希

```text
/tmp/ble_420ms_pilot2_orchestrator.py          d3b5b819…885faadf
/tmp/test_ble_420ms_pilot2_integration.py      1e1fedd0…190adf4e
/tmp/ble_420ms_pilot2_policy.py                805953b3…382000c6（未修改）
/tmp/ble_420ms_pilot2_p2r1_host_20261212.log   b28508ef…77e25bc0
/tmp/ble_420ms_pilot2_policy_20261212.log      3a56dd71…653d8e2
```

`ble_420ms_pilot2_orchestrator.py` 552 行，处于 500–600 行评估带；保持单文件状态机
以便逐条审查所有出口，未拆分。测试文件 584 行，未超过 600 行拆分阈值。

## 2. R1-01～R1-06 关闭情况

| 编号 | 实现 | 测试证据 |
|---|---|---|
| R1-01 | `_finalize()` 从 `load.snapshot_windows()` 生成全窗口数组；计算 `load_min_pps`/`load_max_pps`/`load_ok`/`partial_windows`；故障窗口保留 | `test_first_load_window_failure…`、`test_third_window_failure_stops_at_actual_count`、`test_partial_final_window_is_evidence_only` |
| R1-02 | `_final_load_check()` 在 600 后先 `fence_window()` 等待窗口发布，再 `poll_fault()`；失败不进入 `expect_operator_end` | `test_final_window_failure_after_600_not_pass` |
| R1-03 | 负载失败统一 `INVALID / INVALID_LOAD_DEVIATION`，`disconnect_classification` 不再承担总判决 | 上述三项 + `test_cleanup_failure_vetoes_pass_but_keeps_primary` |
| R1-04 | 结果模型 `primary_status/evidence_complete/cleanup_status` 独立；`finally` 采集 cleanup；最终 PASS 需三者同时成立 | `test_cleanup_failure_vetoes_pass_but_keeps_primary`、`test_cleanup_order_ble_before_serial` |
| R1-05 | `_primary()` 要求 generation 非空、policy.gen == 当前 gen；policy 缺失/gen 不符分别报 `POLICY_LOG_MISSING`/`POLICY_GEN_MISMATCH` | `test_policy_generation_mismatch_stops`、`test_generation_mismatch_never_passes` |
| R1-06 | `CommandTimeout`/`CommandDisconnected`/`CommandError` 三分类；0 重试；成功样本含 `seq/request_id/tx_mono/rx_mono/latency_ms` | `test_command_timeout_is_distinct_and_not_retried`、`test_natural_disconnect_at_599_not_normal`、`test_latency_samples_match_request_ids` |

## 3. 其余审查项处理

- R1-07：`serial.poll_fault()` 每轮命令前检查；`_post_check()` 读取
  `update_requested/conn_update_count/ll_timeout_count/session_count/wifi_events`；
  第二会话和 update request 有独立测试。
- R1-08：`_wait_baseline()` 有界轮询（默认 120s / 3s），同一会话内完成；
  `test_baseline_recovers_within_window`、`test_baseline_invalid_exhausts_and_stops`、
  `test_wifi_unknown_blocks_commands`。
- R1-09：同时校验 `device_id` 与 `build_sha`；`test_device_id_mismatch_stops`。
- R1-10：`serial.arm()` 在基线成功后调用；fake 记录 arm/disarm 次数；
  `test_600_success_then_operator_end` 断言各一次。

## 4. 状态机行为

```text
primary_status  = PASS | INVALID | ABNORMAL | EVIDENCE_INCOMPLETE
primary_reason  = 具体原因
evidence_complete = 全阶段证据是否齐全（与 primary 解耦）
cleanup_status  = PASS | FAIL
final_status    = PASS 仅当 primary=PASS 且 evidence_complete 且 cleanup=PASS
```

主要失败映射：

```text
负载窗口失败/最终窗口失败 -> INVALID / INVALID_LOAD_DEVIATION
命令超时                 -> INVALID / COMMAND_TIMEOUT
自然断连                 -> ABNORMAL / NATURAL_DISCONNECT
断连事件缺失             -> EVIDENCE_INCOMPLETE / DISCONNECT_EVENT_MISSING
update/conn update       -> INVALID / SERIAL_FAULT_*
第二会话/0x222/reset     -> ABNORMAL / SECOND_SESSION|LL_TIMEOUT|DEVICE_RESET
Wi-Fi 基线超时           -> EVIDENCE_INCOMPLETE / WIFI_BASELINE_UNKNOWN
Wi-Fi 基线明确 false     -> INVALID / WIFI_BASELINE_INVALID
身份不符                 -> INVALID / IDENTITY_MISMATCH
```

## 5. 测试结果

```text
集成测试：28/28 PASS（原 12 项语义保留 + 16 项新增边界）
策略测试：35/35 PASS（policy 文件未修改）
py_compile：PASS
设备依赖检查：orchestrator/test 无 pyserial/bleak 导入、无 /dev/ttyUSB0
```

新增边界覆盖：第 3 个窗口失败、最终窗口失败、partial 窗口、cleanup 失败、
timeout、第二会话、update request fault、基线恢复/超时、device_id、policy gen、
延迟 ID 1:1、cleanup 顺序、运行后 update request、serial open 失败、BLE connect
失败。

## 6. Adapter 接口变化（P2-ADAPTER 必须匹配）

```text
serial.open() / arm() / disarm() / expect_operator_end() /
wait_disconnect(timeout) / last_disconnect() / poll_fault() /
evidence() / close() -> str
ble.connect() / device_info() / policy() / session_generation() /
send_device_info(i) -> {ok, request_id, tx_mono, rx_mono, latency_ms} /
disconnect() / close() -> str
load.start(target_ip) / wait_next_window(timeout) / poll_fault() /
fence_window(timeout) / snapshot_windows() / stop_and_join() -> str
wifi.read() -> {sta_connected, sta_has_ip, internet_verified,
                mqtt_connected, connected_ssid, sta_ip}
```

`send_device_info()` 必须分别抛出 `CommandTimeout`/`CommandDisconnected`/
`CommandError`；`serial.evidence()` 必须返回当前 campaign 的 gen 过滤计数。

## 7. 未完成 / 剩余风险

- Runtime Adapter 未实现；fake 的关闭顺序不证明真实线程退出顺序。
- `fence_window()` 的真实阻塞语义、SIGINT 保留 ping 统计尚未实现。
- `tx_mono`/`rx_mono` 必须由 adapter 取“最后一次 GATT 写完成/完整响应解析时刻”；
  fake 只验证数据结构，不验证真实时序。
- Manifest 组装、bundle hash、规范化字节未实现（P2-ADAPTER）。
- 真实串口日志的 gen 过滤与 PREPARE 偏移未实现（P2-ADAPTER）。
- `PILOT_THRESHOLD` 仍未冻结。

## 8. 状态

```text
P2_R1                 = HOST_IMPLEMENTED / TESTS_PASS / PENDING_REVIEW
P2_RUNTIME_ADAPTER    = NOT_IMPLEMENTED
P2_HOST_TESTS_UPDATE  = DONE (P2-R1 scope)
P2_PILOT              = NOT_AUTHORIZED
PILOT_THRESHOLD       = NOT_FROZEN
FORMAL                = NOT_AUTHORIZED

DEVICE                = A2 / dabde5c16 (未接触)
DEVICE / SERIAL / BLE = NOT_AUTHORIZED
BUILD / FLASH / GIT   = NOT_AUTHORIZED
```
