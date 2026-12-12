# D-07-A 交付报告（纯 Host）

> 状态：READY_FOR_REVIEW
> 范围：只编写恢复方案；未读取设备配置、未执行恢复演练、未写配置。
> 未接触设备、串口、BLE；未构建、未烧录；未执行 Git。

## 1. 交付内容

```text
d07a_recovery_plan.md
```

方案覆盖：

1. 恢复前基线：身份、固件、build_sha、配置 schema、证据文件与停止条件；
2. 允许恢复字段：network/static/mqtt 连接字段、类型/取值约束与禁止字段；
3. 恢复步骤：前置检查、只读基线、离线 patch、单次写入、恢复后核对、失败处理；
4. 验证标准：配置内容、设备运行态、业务连通性三类分别判定；
5. 授权边界：文档通过不等于恢复授权；串口 OPEN、BLE、写入、重启、
   重连、OTA 均需另行授权。

## 2. 依据

方案中的字段名、类型和生效方式来自当前仓库事实源，不是设备实测值：

```text
contract/v1/commands.json
contract/v1/states.json
main/config_apply.c
main/config.c
main/config.h
docs/protocol/BLE命令协议规范.md
docs/protocol/BLE微信小程序交互协议_T4_2026-10-24.md
```

未读取设备 `config.get`、`network.status`、`device.info` 或启动日志。

## 3. 验收对照

```text
D07_A_SCOPE       = READY_FOR_REVIEW
D07_A_DOCUMENT    = READY_FOR_REVIEW
D07_A_HOST_ONLY   = PASS
DEVICE_TOUCH      = NONE
SERIAL_OPEN       = NONE
BLE_CONNECT       = NONE
CONFIG_READ       = NONE
CONFIG_WRITE      = NONE
RESTORE_EXERCISE  = NOT_RUN
```

说明：`D07_A_SCOPE`/`D07_A_DOCUMENT` 的最终 `REVIEW_PASS` 由你复核后给出，
本报告不自行升级。

## 4. 关键设计点

- 恢复 PASS 必须同时满足配置内容一致、设备运行态恢复、业务连通性恢复；
- 写入成功、`changed` 正确或 `cleanup_state=ok` 都不能单独作为恢复 PASS；
- `network`/static 字段的固件生效方式是 reboot，`mqtt` 字段是 subsys；
  未获副作用授权时，即使字段在允许集合内也不得执行；
- 写请求结果不确定时不得重发，标记 `RESTORE_UNKNOWN` 并停止；
- 口令/token 不写入 patch、日志、终端、截图或 Git；只记录 `*_set`；
- 基线为空/未设置的字段不能用普通写回恢复（`empty_keeps`/clear 标志限制），
  必须在测试授权阶段排除或另行授权清除路径；
- 恢复基线必须绑定本次设备、本次 build_sha 和本次授权。

## 5. 未覆盖 / 待后续授权

- 实际 `config.get` 基线值未采集；
- 恢复演练未执行；
- 重启后的重连/重新登录流程未验证；
- 串口 OPEN 的复位副作用未在本轮触发；
- D-04、D-05 仍 OPEN；Pilot/阈值冻结/Formal 未授权。

## 6. 状态

```text
D-07-A             = READY_FOR_REVIEW
D-04 / D-05 / D-07 = OPEN
P2_PILOT           = NOT_AUTHORIZED
PILOT_THRESHOLD    = NOT_FROZEN
FORMAL             = NOT_AUTHORIZED
DEVICE / SERIAL/BLE = NOT_AUTHORIZED
BUILD / FLASH      = NOT_AUTHORIZED
GIT                = NONE
```
