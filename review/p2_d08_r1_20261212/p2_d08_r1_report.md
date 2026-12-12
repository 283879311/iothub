# P2-D08-R1 修复报告（TOCTOU）

> 状态：FIXED / PENDING_REVIEW
> 范围：只修 `pilot2_env.py` 的文件打开/读取路径与重复 JSON key。
> 未修改 D-09 的 `run_host_tests.sh` / `sources.lock`，未修改 D-06。
> 未重跑 45 项测试或 C 的 600 命令测试；未读取真实凭据；未接触设备；
> 未构建、未烧录；按授权未执行 Git。

## 1. 结论

```text
D08-R1 TOCTOU           = FIXED / PENDING_REVIEW
D-08                     = PENDING_REVIEW
D-09                     = REVIEW_PASS（保持既有审查结论）
D-06                     = REVIEW_PASS（DRAFT ONLY）
```

## 2. 修复内容

### 2.1 消除检查与打开之间的路径竞态

旧实现先 `is_symlink()` / `stat()`，再按路径 `open()`；路径在两步之间可被
替换。

新实现 `_open_checked()`：

1. `os.open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK)`；
2. 对返回的文件描述符执行 `os.fstat(fd)`；
3. 校验普通文件与 `0600` 及更严格权限；
4. 通过 `os.fdopen(fd, ...)` 从同一描述符读取 JSON；
5. 不再按路径二次打开。

`O_NOFOLLOW` 原子拒绝最终路径组件符号链接；`O_NONBLOCK` 防止 FIFO/设备
打开阻塞；`O_CLOEXEC` 避免描述符继承。

### 2.2 重复 JSON key

`json.load(..., object_pairs_hook=_reject_duplicate_keys)` 在解析阶段拒绝
重复字段；错误消息只包含字段名，不包含值。

### 2.3 未改变

- 字段集合、校验规则、脱敏输出、`load_or_exit()` 行为不变；
- 未新增默认凭据、未读取 `.local/`、未执行真实登录；
- 未修改 `pilot2_p99.py`、`ble_420ms_pilot2_*.py`、D-09 运行脚本。

## 3. 测试

```text
D-08 tests  20/20 PASS
```

原有 16 项全部保留，新增 4 项：

```text
目录路径拒绝
FIFO 拒绝且不阻塞
打开后路径被替换仍读取已打开 fd
重复 JSON key 拒绝
```

新增路径替换测试在 `os.fdopen` 前把原路径替换为符号链接；加载器仍返回
原文件内容，证明读取绑定已打开的 fd，而不是重新按路径打开。

## 4. 哈希

```text
pilot2_env.py       9fbcc974944dcea46656c3d0500072535d77f8210d259c8e5fd8239adca0a902
test_pilot2_env.py  bbc76941ad28a75bc787baf280705c8a76352d373550e3bbdc9663c752192df6
```

修复前（已审查快照）：

```text
pilot2_env.py       53605fb1a9602eab91a4f43d4901d1b4eed4626d9001676833ea6d010f615b9d
test_pilot2_env.py  7a7a8a71fac6f5434446bd04bfe9354828b242029488d542b0a4b92b5a80db02
```

## 5. 证据文件

```text
pilot2_env.py
test_pilot2_env.py
d08_r1_tests.log
d08_r1.patch
fixed_dir_SHA256SUMS
SHA256SUMS
```

`fixed_dir_SHA256SUMS` 是修复后 `tools/ble_pilot2/SHA256SUMS` 的快照
（`40b1807e…`）。D-09 的旧 snapshot ZIP 与 45 项日志未重新生成；它们仍
对应上一提交的审查状态。D-09 若需重新冻结，应在 D-08 通过后单独处理。

## 6. 残余

- 未增加文件所有者 uid 检查；当前边界是普通文件 + `0600` + fd 读取。
- 未处理父目录符号链接竞态；`O_NOFOLLOW` 只覆盖最终路径组件。
- `freeze_readiness()` 不验证正式 Pilot 原始证据或审批记录真实性；
  D-06 仍只是草案。
- D-04 / D-05 / D-07 仍 OPEN；Pilot、阈值冻结、Formal 均未授权。
