# P2-ADAPTER-B 报告（Runtime 接线 + Fake Transport）

> 状态：HOST_FIXED / TESTS_PASS / PENDING_REVIEW（B-FIX2）
> 范围：SerialSession、BleSession/WifiProbe、LoadSession、真实 transports、RuntimeBundle。
> 未修改 orchestrator；未连接设备、未打开串口、未调用 BLE；未构建、未烧录、未 Git。
> B 通过不代表设备 Pilot 授权；PILOT_THRESHOLD 仍未冻结。

## 1. 交付物

```text
ble_420ms_pilot2_runtime_serial.py        289 行
ble_420ms_pilot2_runtime_ble.py           147 行
ble_420ms_pilot2_runtime_load.py          249 行
ble_420ms_pilot2_transports.py            203 行
ble_420ms_pilot2_runtime.py                66 行
test_ble_420ms_pilot2_runtime_serial.py   248 行
test_ble_420ms_pilot2_runtime_ble.py      178 行
test_ble_420ms_pilot2_runtime_load.py     247 行
test_ble_420ms_pilot2_runtime_contract.py 167 行
p2_adapter_b_report.md
SHA256SUMS
p2_adapter_b_*.log
```

## 2. SerialSession

- 单次 `transport.open()`；重复 open 抛错；不 reopen。
- 单 reader 线程；原始字节写 `serial.log`。
- Parser 在 open 时 arm，使 BLE 连接前就能读取本会话
  `session begin`/`central connected`/policy。
- Host 调用 `arm()` 时记录 campaign evidence 基线；`poll_fault`/`evidence`
  使用增量计数，arm 前的 update/conn/reset/wifi 不计入 campaign。
- `session_count` 也按 campaign 基线折算为 1/2：arm 前已有多个 session
  不会触发 second_session；arm 后新增 session 才触发。
- `arm()` 建立 Reader/Parser 屏障：暂停新 read，等待当前 read/parser
  处理完成且 transport pending 归零；建立基线前检查 `_error` 和 Reader
  线程存活。任一项失败抛 `SerialSessionError`，不建立基线、不继续 campaign。
- `wait_disconnect()` 只接受 arm 之后、当前 gen 的断连事件。
- `poll_fault` 映射 update/conn/ll/session_count/reset/wifi/serial_error。
- `close()`：停 reader、join、parser.flush、fsync 日志、关闭 transport。

## 3. BleSession / WifiProbe

- 单次 `transport.connect()` + login；第二次 connect 抛错。
- `connect()` 必须等到 SerialSession 出现同 gen 的 policy；连接返回本身
  不算证据成立。
- `device_info`/`send_device_info` 使用 `retries=0, allow_relogin=False,
  allow_reconnect=False`；Host 的 `device.info` timeout 固定 2.0s。
- `send_device_info` 要求 request_id 与 tx/rx 时间戳；latency 由
  `(rx_time - tx_time) * 1000` 计算。
- 异常映射：BleTransportTimeout→CommandTimeout、
  BleTransportDisconnected→CommandDisconnected、其他→CommandError。
- WifiProbe 使用同一 BleSession 发 `network.status`，不重试。

## 4. LoadSession

- worker 线程顺序跑窗口；每窗口两个 ping：
  `-n -c 500 -i 0.019 -s 1400 -W 1 -q <target>`。
- `WindowStore.publish` 分配 1-based ID；gate 1/2 保留。
- 统计：两个进程 sent/recv、实际墙钟 elapsed、loss、pps、ok、partial。
- `wait_next_window` 返回已发布窗口（包括失败窗口），超时才返回 None。
- 完整失败窗口置 fault 并停止 worker；partial 在非 fence/stop 情况下也置
  fault；fence 产生的 partial 不置 fault。
- `fence_window`：停止调度、等待当前窗口；超时 SIGINT 产生 partial。
  若 Worker 仍未退出，返回 None 且不 freeze store，交由 Host 判
  EVIDENCE_INCOMPLETE；只有 Worker 收敛后才 freeze 并返回最后窗口。
- `stop_and_join`：SIGINT→terminate/kill，join worker；只有确认 Worker
  已退出才 freeze store。Worker 仍存活时返回 `load_worker_join_timeout`，
  保持未冻结，交由 Host 记录 cleanup failure。
- `published/snapshot/version` 委托 WindowStore；读取不改变版本。

## 5. Transports / RuntimeBundle

- `PySerialTransport`：单次 pyserial open，DTR/RTS 按特性化设置，读取/关闭。
- `SubprocessPingRunner`：两个 ping 子进程、wait/signal/kill。
- `BleakTransport`：bleak + tools/ble_p0 Session；单连接、login、request；
  超时/断开映射为 BleTransportTimeout/Disconnected。
- `RuntimeBundle`：按 load→BLE→serial 顺序 close；真实 transport 只在
  `build_runtime()` 内懒加载，Host 测试不 import transports。

## 6. 测试结果

```text
SerialSession          15/15 PASS
BleSession/WifiProbe   11/11 PASS
LoadSession             8/8  PASS
Runtime contract        1/1  PASS（orchestrator + fake runtime）
A 批 WindowStore       20/20 PASS
A 批 SerialLogParser   26/26 PASS
Host 集成回归          63/63 PASS
Host 策略回归          35/35 PASS
py_compile             PASS
依赖检查               适配器/测试无顶层 serial/bleak/端口依赖
```

B-FIX1/B-FIX2 针对性回归：

```text
test_arm_barrier_timeout_raises
test_arm_waits_for_inflight_reader
test_arm_fails_after_reader_error
test_arm_fails_after_log_write_error
test_pre_arm_sessions_do_not_fault
test_fence_timeout_returns_none_without_freezing
test_fence_partial_converges_and_freezes
test_stop_join_timeout_does_not_freeze
```

Runtime contract 覆盖完整 3 命令 PASS 路径：serial open/arm、BLE
generation/policy、network.status、gate、命令、fence、operator 0x213、
cleanup。

## 7. 残余

- 真实 PySerial/BleakTransport 未在设备上执行；B 只验证 fake transport 契约。
- `BleakTransport` 依赖 tools/ble_p0 与 bleak 版本；需在 D 阶段设备执行审查。
- 真实 10s 窗口、ping 统计、SIGINT partial 仍需设备验证。
- B 通过不代表 Pilot；100pps 门槛、p99 阈值和 Formal 均未授权。
- 未实现 manifest。

## 8. 状态

```text
P2_ADAPTER_A           = REVIEW_PASS
P2_ADAPTER_B           = HOST_FIXED / TESTS_PASS / PENDING_REVIEW
P2_ADAPTER_C           = PENDING
P2_ADAPTER_D           = NOT_AUTHORIZED

P2_R1_FIX5             = FINAL_ACCEPTANCE_PASS
HOST_STATE_MACHINE     = REVIEW_PASS
P2_PILOT               = NOT_AUTHORIZED
PILOT_THRESHOLD        = NOT_FROZEN
FORMAL                 = NOT_AUTHORIZED

DEVICE                 = A2 / dabde5c16（未接触）
DEVICE / SERIAL / BLE  = NOT_AUTHORIZED
BUILD / FLASH / GIT    = NOT_AUTHORIZED
```
