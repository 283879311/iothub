# D-05 短时负载执行报告 r2（FAIL_STOP：窗口 1 pps 不足）

> 状态：D05_OVERALL = FAIL_STOP / LOAD_INFEASIBLE
> 原因：窗口 1 实际 pps=74.54，低于 95–105 下限；按方案停止。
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
SSID 校验                = PASS（使用 .local 第二条长期在线 SSID）
target IP                = 已取得（仅记录 SHA256）
Window 1                 = FAIL，pps=74.54
Window 2/3               = NOT_RUN
device.status            = NOT_RUN
BLE disconnect           = DONE
配置读取/写入            = NONE
串口 OPEN                = NONE
```

## 2. 停止原因

按 D-05 方案，每个窗口必须满足：

```text
sent == 1000
partial == false
95 <= pps <= 105
window_elapsed_s 来自双进程统一墙钟
```

窗口 1 实际结果：

```text
pps = 74.54
```

低于下限 95，按方案立即停止：

- 未运行窗口 2/3；
- 未发送 `device.status`；
- 未重试、未延长窗口、未切换目标、未修改配置。

## 3. 判定

```text
D05_IDENTITY_MATCH       = PASS
D05_BLE_CONNECTION       = PASS
D05_TARGET_IP            = PASS（SSID 匹配）
D05_WINDOW_SEQUENCE      = FAIL_STOP（窗口 1 未达标）
D05_PPS_RANGE            = FAIL（74.54 < 95）
D05_BLE_COMMAND_PATH     = NOT_RUN
D05_EVIDENCE_COMPLETE    = PARTIAL（失败窗口未写入窗口快照）
D05_OVERALL              = FAIL_STOP / NOT_PASS

D05_P99                  = NOT_COMPUTED
PILOT_THRESHOLD          = NOT_FROZEN
FORMAL                   = NOT_AUTHORIZED
```

## 4. 证据

```text
d05_run_r2.py            本次执行脚本
d05_exec.log             安全摘要日志
d05_device_info.json     device.info 响应
d05_network_status.json  脱敏后的 network.status
d05_result.json          执行状态、错误、IP/SSID 哈希
```

没有保存 BLE 原始帧、token、口令、SSID 明文、IP 或 MAC。

失败窗口没有写入 `d05_load_windows.json`，因为脚本只在三个窗口全部通过后
写窗口快照；本轮按失败停止，未补跑，也未重试。

## 5. 当前状态

```text
D-05               = FAIL_STOP / NOT_PASS
D05_PLAN           = REVIEW_PASS
D-04               = PASS_WITH_INFERENCE / CLOSED
D-07-A             = PENDING_REVIEW（D-05 前置标注）
D-07-B             = NOT_AUTHORIZED
P2_PILOT           = NOT_AUTHORIZED
PILOT_THRESHOLD    = NOT_FROZEN
FORMAL             = NOT_AUTHORIZED
SERIAL_OPEN        = NONE
CONFIG_WRITE       = NONE
GIT                = NONE
```
