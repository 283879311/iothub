# BLE Pilot-2 Host package（D-09 / D-08 / D-06）

本目录是 Pilot-2 运行源码的固定 Host 目录，替代此前 `/tmp` 下的零散文件。
它只包含纯 Host 代码、测试和证据入口；不访问设备、串口或 BLE。

## 范围

```text
D-09  fixed run directory + source snapshot + SHA256 + isolated replay
D-08  credential/endpoint loader + fail-closed + redaction tests
D-06  p99 definition + sample validity + freeze-process draft (NOT frozen)
```

状态：

```text
D-09 = HOST_REPLAY_READY / PENDING_REVIEW
D-08 = HOST_IMPLEMENTED / PENDING_REVIEW
D-06 = DRAFT_READY / PENDING_REVIEW
P2_PILOT / FORMAL = NOT_AUTHORIZED
DEVICE / SERIAL / BLE / BUILD / FLASH = NOT_AUTHORIZED
```

## 布局

```text
ble_420ms_pilot2_*.py     已批准的 A/B/C/Host1 源码快照（未修改）
pilot2_env.py             D-08 凭据/端点加载器
pilot2_p99.py             D-06 p99 定义与冻结流程草案
test_pilot2_env.py        D-08 测试
test_pilot2_p99.py        D-06 测试
test_ble_420ms_pilot2_*.py 既有 Host 测试
support/                  C Fake Runtime 测试夹具
sources.lock              11 个源码快照的哈希与来源
run_host_tests.sh         固定目录隔离重放入口
SHA256SUMS                本目录文件哈希
```

`support/test_ble_420ms_pilot2_c_integration.py` 仅作为 Pilot 测试的夹具来源，
`run_host_tests.sh` 不执行其中的 C 600 命令集成测试。

## D-09 固定目录重放

```bash
cd tools/ble_pilot2
./run_host_tests.sh
```

脚本会先导入全部固定目录模块并断言 `__file__` 均位于本目录，再执行：

```text
test_pilot2_env                  16 tests
test_pilot2_p99                  10 tests
test_ble_420ms_pilot2_manifest   12 tests
test_ble_420ms_pilot2_pilot       7 tests
```

不使用 `/tmp` 中的模块，不执行 C 的 600 命令测试。

## D-08 凭据/端点注入

加载器只从仓库外的 mode-0600 JSON 文件读取，不接收命令行秘密、不提供默认
凭据。文件路径可由 `IOTHUB_PILOT2_ENV_FILE` 指定。

示例结构（仅字段名，值是占位符，不得写入真实秘密）：

```json
{
  "serial_port": "/dev/serial/by-id/<device>",
  "ble_address": "AA:BB:CC:DD:EE:FF",
  "username": "<user>",
  "password": "<secret>",
  "p0_tools_path": "/path/to/tools/ble_p0",
  "serial_log_path": "/path/to/run/serial.log"
}
```

拒绝条件：

- 文件缺失、符号链接、非普通文件、权限宽于 `0600`；
- JSON 非对象、缺字段、空字段、类型错误、未知字段；
- `serial_port` 非 `/dev/` 绝对路径；
- `ble_address` 非冒号分隔 BLE 地址；
- `p0_tools_path` 不是已存在目录；
- `serial_log_path` 是目录。

`repr()`、`redacted()`、`describe_env()` 和错误消息均不包含用户名/口令值。
测试使用合成值，不读取 `.local/` 或任何真实凭据。

## D-06 p99 草案

```text
method          nearest_rank
percentile      0.99
metric          command_rtt_ms
sample unit     one successful command response
pilot minimum   600 samples
draft formula   max(100, ceil_to_10ms(1.5 * p99_ms))
short window    LOAD_FEASIBILITY_ONLY
freeze state    DRAFT_NOT_FROZEN
```

- D-05 的 10 秒窗口只能给出 `LOAD_FEASIBILITY_ONLY` 观察值；
- `freeze_readiness()` 要求 `evidence_kind=FORMAL_PILOT`、完整正式 Pilot、
  至少 600 样本、明确审批人与审批时间、明确阈值和来源；
- 最强结果只有 `READY_FOR_REVIEW`，任何路径都不会设置 `frozen=True`；
- 不修改既有 `ble_420ms_pilot2_policy.p99_limit_ms()`，也不改变正式 Pilot 门槛。

## 边界

- 不打开 `/dev/ttyUSB*`，不扫描/连接 BLE，不发送设备命令；
- 不读取真实凭据，不访问 `.local/test-env.md`；
- 不构建、不烧录、不改配置；
- 本目录文件尚未提交 Git（按本轮授权禁止 Git）。
