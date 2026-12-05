# cmd_net_job host harness

`main/cmd_net_job.c` 的 host 回归：job/trial 归属、J 锁窗口、cleanup claim 与
finish 语义。构建时定义 `APP_CMD_NET_JOB_TEST=1`，生产构建不编译该宏下的
测试 hook 与 port 注入入口。

## 运行

```bash
make -C tests/cmd_net_job clean
make -C tests/cmd_net_job run
```

依赖：`cc`、`make`、POSIX pthread。不需要 ESP-IDF，不连接设备。

## 预期结果

```text
T01..T08   PASS
T09a       EXPECTED（冻结设计中的已知语义差异，不是普通 PASS）
T09b       PASS
T10..T12   PASS
T13        PASS（注册表幂等/冲突/容量/条件注销）
T14        PASS（初始化失败路径注入：错误码 + attr 清理计数）
summary: 0 failed
```

`EXPECTED` 计入非失败；任何 `FAIL` 都会使退出码非 0。runner 对每个用例设 15s
超时，超时后终止子进程并记 `TIMEOUT`/失败。

## 文件

- `test_cmd_net_job.c`：15 个用例（T01–T14）与 hook 控制器；
- `job_port_shim.c/.h`：host 侧的锁、BLE、cleanup、时钟 port；
- `stub/`：仅为让 `cmd_net_job.c` 的 include 成立；生产实现块在测试宏下不编译；
- `Makefile`：链接 `main/` 下被测源文件与 `tests/operation_host` 的 RTOS shim。

## 上下文生命周期

- 用例中的 `run_ctx_t` 均使用 static 存储，覆盖整个 fork 子进程；worker 最迟在进程退出时终止，注册表裸指针在 worker 使用期间始终有效。
- 登记按 `(op, ctx)` 匹配：同 op 同 ctx 为幂等成功，同 op 不同 ctx 或容量满直接失败；注销同时匹配 `(op, ctx)`，旧 worker 不会删除新登记。

## 边界

- 只验证 host 可覆盖的控制流与并发窗口，不等同于 ESP-IDF 目标构建或设备验收；
- `APP_CMD_NET_JOB_TEST` 未定义时，`main/cmd_net_job.c` 中的测试 hook 是空操作；
- 测试产物 `cmd_net_job_test` 由 `.gitignore` 忽略。
