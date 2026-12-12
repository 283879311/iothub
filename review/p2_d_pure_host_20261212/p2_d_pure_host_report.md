# P2-D 纯 Host 包报告（D-09 / D-08 / D-06）

> 状态：HOST_IMPLEMENTED / TESTS_PASS / PENDING_REVIEW
> 范围：固定 run directory、凭据/端点注入、p99 冻结流程草案。
> 未接触设备、串口、BLE；未构建、未烧录；未读取真实凭据。
> 按本轮授权未执行 Git 操作，固定目录当前为未提交文件。

## 1. 结论

```text
D-09 fixed run directory   = HOST_REPLAY_READY / PENDING_REVIEW
D-08 credential injection  = HOST_IMPLEMENTED / PENDING_REVIEW
D-06 p99 freeze draft      = DRAFT_READY / PENDING_REVIEW

D-04..D-09                 = 仍 OPEN（本包只关闭 D-09 的 Host 部分）
P2_PILOT / FORMAL          = NOT_AUTHORIZED
DEVICE / SERIAL / BLE      = NOT_AUTHORIZED
BUILD / FLASH              = NOT_AUTHORIZED
GIT                        = NONE（按授权）
```

本包不把“Host 可重放”解释为设备条件已满足，也不冻结任何 p99 阈值。

## 2. 固定目录（D-09）

```text
/home/tc/esp/workspace/iothub/tools/ble_pilot2/
```

目录包含：

```text
11 个已批准源码快照（A/B/C/Host1）
pilot2_env.py / pilot2_p99.py   本批新增
test_pilot2_env.py / test_pilot2_p99.py
既有 manifest / pilot 测试
support/ C Fake Runtime 夹具
sources.lock                    11 个源码哈希与来源
run_host_tests.sh               固定目录隔离重放入口
SHA256SUMS                      21 个文件哈希
README.md
```

`run_host_tests.sh` 先导入全部固定目录模块，断言每个 `__file__` 都位于
`tools/ble_pilot2/` 下，且 `PYTHONPATH` 不含 `/tmp`；随后执行：

```text
test_pilot2_env                  16/16 PASS
test_pilot2_p99                  10/10 PASS
test_ble_420ms_pilot2_manifest   12/12 PASS
test_ble_420ms_pilot2_pilot       7/7 PASS
合计                              45/45 PASS
```

从 `/` 调用同一脚本再次得到 45/45 PASS；将 snapshot ZIP 解压到临时目录后
再次执行仍为 45/45 PASS，证明不依赖调用方 cwd、原固定目录或 `/tmp` 中的
旧模块。C 的 600 命令集成测试未执行。

源码快照哈希与已批准版本一致，例如：

```text
manifest      512d3da2…  P2-D-HOST1 REVIEW_PASS (H3)
pilot         4d89fbc0…  P2-D-HOST1 REVIEW_PASS
orchestrator  e8edd234…  P2-R1-FIX5 Host final acceptance
transports    30b23673…  P2-ADAPTER-B REVIEW_PASS
```

完整列表见 `sources.lock` 与 `fixed_dir_SHA256SUMS`。

## 3. D-08 凭据/端点注入

`pilot2_env.py`：

- 只从仓库外 mode-0600 JSON 文件加载；路径可由
  `IOTHUB_PILOT2_ENV_FILE` 指定；
- 不接受命令行秘密、不提供默认用户名/口令；
- `serial_port` 必须是 `/dev/` 绝对路径；`ble_address` 必须是冒号分隔地址；
- 拒绝缺失/空/类型错误/未知字段、JSON 非对象、符号链接、非普通文件、
  宽于 0600 的权限；
- `repr()`、`redacted()`、`describe_env()` 和错误消息只暴露字段名/存在标志，
  不包含用户名或口令值。

测试 16/16 PASS，覆盖：

```text
合法加载 + 脱敏
logging 不写秘密
缺文件 / 缺字段 / 空字段 / 类型错误
非法 JSON / 非对象 JSON
0644 权限拒绝
符号链接拒绝
未知字段拒绝
非法 serial/BLE 端点拒绝
可选路径校验
环境变量路径解析
错误消息不泄漏 secret
fail-closed 异常退出
```

测试使用合成值，未读取 `.local/`，未使用真实凭据，未执行真实登录。

## 4. D-06 p99 草案

定义：

```text
method          nearest_rank
percentile      0.99
metric          command_rtt_ms
sample unit     one successful command response
pilot minimum   600 samples
formal window   complete formal Pilot run; all successful command samples
short window    10s load-feasibility window; observational only
draft formula   max(100, ceil_to_10ms(1.5 * p99_ms))
freeze state    DRAFT_NOT_FROZEN
threshold       FORMAL_PILOT_APPROVAL only
```

`freeze_readiness()` 要求：

1. `evidence_kind=FORMAL_PILOT`；
2. 正式 Pilot 完整；
3. 至少 600 个有效样本；
4. 明确审批人和审批时间；
5. 明确阈值及来源。

最强结果只有 `READY_FOR_REVIEW`，任何路径都不会返回 `frozen=True`。
D-05 的 10 秒窗口只能标记 `LOAD_FEASIBILITY_ONLY`，即使样本数超过 600
也不能冻结。

策略哈希：

```text
pilot2_p99 policy_sha256
9876ef66295c594ae08e038cf154702a98ea929e9d8902fd3cadb5c6e0fcc272
```

测试 10/10 PASS，覆盖 nearest-rank、非法样本、样本不足、短窗口不可冻结、
正式 Pilot 仅 `READY_FOR_REVIEW`、缺少审批/阈值不通过。

未修改既有 `ble_420ms_pilot2_policy.p99_limit_ms()`，未改变正式 Pilot 门槛。

## 5. 证据文件

```text
d09_replay_from_fixed_dir.log
d09_replay_from_root.log
d09_replay_from_zip.log
d08_tests.log
d06_tests.log
d06_policy_hash.log
sources.lock
fixed_dir_SHA256SUMS
tools_ble_pilot2_snapshot.zip
tools_ble_pilot2_snapshot.zip.sha256
SHA256SUMS
```

## 6. 边界与残余

- 未打开 `/dev/ttyUSB*`，未扫描/连接 BLE，未发送设备命令；
- 未读取 `.local/test-env.md` 或任何真实凭据；
- 未构建、未烧录、未改 BlueZ/Wi-Fi/MQTT 配置；
- 按授权未执行 Git；`tools/ble_pilot2/` 为未跟踪目录，需在后续授权中
  决定提交/归档方式；
- D-04（设备身份）、D-05（短窗负载）、D-07（恢复方案/演练）仍 OPEN；
- D-09 的“固定目录”只证明 Host 可独立重放，不证明设备执行条件具备。

## 7. 当前状态

```text
P2_ADAPTER_A/B/C       = REVIEW_PASS
D-01 bleak             = REVIEW_PASS
D-02 manifest          = REVIEW_PASS
D-03 Pilot runner      = REVIEW_PASS
P2_D_HOST1             = REVIEW_PASS

D-09 fixed run dir     = HOST_REPLAY_READY / PENDING_REVIEW
D-08 credential inject = HOST_IMPLEMENTED / PENDING_REVIEW
D-06 p99 draft         = DRAFT_READY / PENDING_REVIEW

D-04 / D-05 / D-07     = OPEN
P2_ADAPTER_D           = EXECUTION_CONDITIONS_NOT_READY
P2_PILOT               = NOT_AUTHORIZED
PILOT_THRESHOLD        = NOT_FROZEN
FORMAL                 = NOT_AUTHORIZED
```
