# P2-ADAPTER-C 报告（Host 集成验收）

> 状态：HOST_IMPLEMENTED / TESTS_PASS / PENDING_REVIEW
> 范围：Orchestrator + Fake Runtime 完整流程、两个失败出口、cleanup/快照/
> generation/版本一致性、依赖检查。
> 未修改 A/B 已通过模块；未接触设备、串口、BLE；未构建、未烧录、未 Git。

## 1. 交付物

```text
test_ble_420ms_pilot2_c_integration.py  286 行
p2_adapter_c_report.md
DEPENDENCIES.md
sources/                                7 个输入模块快照
SHA256SUMS
p2_adapter_c_c.log
p2_adapter_c_dependency_replay.log
p2_adapter_c_serial.log
p2_adapter_c_ble.log
p2_adapter_c_load.log
p2_adapter_c_contract.log
p2_adapter_c_a_windows.log
p2_adapter_c_a_logparse.log
p2_adapter_c_host_integration.log
p2_adapter_c_host_policy.log
```

C 批只新增测试文件，未修改 orchestrator、WindowStore、Parser、Runtime
适配器或 transports。

`DEPENDENCIES.md` 固定 C 实际导入的 7 个模块 SHA256、来源和快照；
`sources/` 提供逐字节副本；`p2_adapter_c_dependency_replay.log` 记录用
快照重放 C 测试 4/4 PASS。

## 2. 集成验收内容

### 2.1 600 命令完整 PASS 流程

使用真实 Runtime 适配器 + Fake Transport：

- SerialSession：open 一次、arm、generation/policy、operator 0x213、close；
- BleSession：connect/login 一次、identity、network.status、600×device.info；
- LoadSession：1-based 窗口、gate 1/2、fence、snapshot；
- WifiProbe：同一 BLE 会话。

断言：

```text
final_status = PASS
commands_completed/success = 600
latency_samples = 600，request_id 全唯一
load_gate_complete/load_snapshot_complete/load_ok = true
cleanup_status = PASS
generation = 3，policy.gen = 3
published_windows 前两项 = [1,2]
snapshot_windows == published_windows
window_version 读取前后不变
serial open/close 各 1；BLE connect/close 各 1
```

### 2.2 `SERIAL_ARM_FAILED` 不得 PASS

在 baseline 之后、arm 之前注入 SerialSession Reader 错误：

- `SerialSession.arm()` 抛 `SerialSessionError`；
- Orchestrator 结果为 `EVIDENCE_INCOMPLETE / SERIAL_ARM_FAILED_*`；
- `commands_completed=0`，load version=0；
- 最终 `FAIL`，cleanup 正常完成。

### 2.3 `LOAD_WORKER_JOIN_TIMEOUT` 不得 PASS

Load worker 在第二个窗口后阻塞且忽略 SIGINT/kill：

- fence 返回 None，Host 判 `LOAD_FENCE_MISSING / EVIDENCE_INCOMPLETE`；
- cleanup `stop_and_join()` 返回 `load_worker_join_timeout`；
- `cleanup_status=FAIL`，最终 `FAIL`；
- Worker 未退出时 store 不冻结；
- 后续 Worker 退出后可再次 cleanup 并安全 freeze。

## 3. 回归结果

```text
C 集成                 4/4 PASS
SerialSession         15/15 PASS
BleSession/WifiProbe  11/11 PASS
LoadSession            8/8  PASS
Runtime contract       1/1  PASS
A WindowStore         20/20 PASS
A SerialLogParser     26/26 PASS
Host 集成             63/63 PASS
Host 策略             35/35 PASS
py_compile            PASS
依赖检查              无顶层 serial/bleak/端口依赖；C 测试 sys.modules
                      不含 serial/bleak
```

## 3.1 输入依赖基线

C 测试导入的 7 个模块已在 `DEPENDENCIES.md` 固定 SHA256，并在 `sources/`
提供逐字节快照：

```text
orchestrator   e8edd234…ddbcd
policy         805953b3…000c6
logparse       6636d239…693a
windows        90f1354f…6bbcc7
runtime_serial 06523219…b869d
runtime_ble    3370c007…40cdb
runtime_load   81ff14f8…d3a39
```

`runtime_serial/ble/load` 来源为 B evidence 分支
`evidence/p2-adapter-b-20261212` commit `4f63ddcf`；其余为 Host/A 本地最终
验收版本，快照随 C 包提供。重放命令和 Python 版本见 `DEPENDENCIES.md`。

## 4. 残余

- C 只证明 Host/Fake Runtime 集成语义；真实 pyserial/bleak、设备时序、
  10s 窗口、SIGINT、GATT 时间戳仍需 D 阶段执行审查。
- C 通过不代表 Pilot/Formal 授权；`PILOT_THRESHOLD` 未冻结。
- 未实现 manifest。

## 5. 状态

```text
P2_ADAPTER_A           = REVIEW_PASS
P2_ADAPTER_B           = REVIEW_PASS
P2_ADAPTER_C           = HOST_IMPLEMENTED / TESTS_PASS / PENDING_REVIEW
P2_ADAPTER_D           = NOT_AUTHORIZED

P2_R1_FIX5             = FINAL_ACCEPTANCE_PASS
HOST_STATE_MACHINE     = REVIEW_PASS
P2_PILOT               = NOT_AUTHORIZED
PILOT_THRESHOLD        = NOT_FROZEN
FORMAL                 = NOT_AUTHORIZED

DEVICE                 = A2 / dabde5c16（未接触）
DEVICE / SERIAL / BLE  = NOT_AUTHORIZED
BUILD / FLASH          = NOT_AUTHORIZED
GIT                    = NONE
```
