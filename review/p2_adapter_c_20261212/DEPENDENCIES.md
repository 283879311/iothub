# P2-ADAPTER-C 输入依赖基线

> 状态：PENDING_REVIEW
> 目的：固定 C 测试实际导入的源码版本，使 C 证据可从快照复现。
> 本文件只增加证据基线，不修改 Orchestrator、Policy、A/B 模块或 transports。

## 1. 运行环境

```text
Python  3.12.3
Platform linux x86_64
```

## 2. 输入模块

| 模块 | SHA256 | 来源 | 快照 |
|---|---|---|---|
| `ble_420ms_pilot2_orchestrator.py` | `e8edd2342ad26bff88ead5fa06c50eb9088af965e318d93390e85cbf127ddbcd` | P2-R1-FIX5 Host 最终验收版本（本地 `p2r1_fix5_20261212`） | `sources/ble_420ms_pilot2_orchestrator.py` |
| `ble_420ms_pilot2_policy.py` | `805953b3794bc7aef7c89844801752c2b69f6a9638ed0e83760ed5aa382000c6` | P2-R1 以来未修改的 policy | `sources/ble_420ms_pilot2_policy.py` |
| `ble_420ms_pilot2_windows.py` | `90f1354f282fe1bfd1e39e4e6a7ee685d9853e434b9bd2517ede9dd8e06bbcc7` | P2-ADAPTER-A REVIEW_PASS 版本（本地 `p2_adapter_a_20261212`） | `sources/ble_420ms_pilot2_windows.py` |
| `ble_420ms_pilot2_logparse.py` | `6636d239e306e188bcd7ac9c6a9c1732710dbe47d11a46d0b194b27b7ff3693a` | P2-ADAPTER-A REVIEW_PASS 版本（本地 `p2_adapter_a_20261212`） | `sources/ble_420ms_pilot2_logparse.py` |
| `ble_420ms_pilot2_runtime_serial.py` | `06523219dd1d0f1f0be1c37e4bcc72edb291df324cf1eab285312f2570bd869d` | `evidence/p2-adapter-b-20261212` commit `4f63ddcf30575a10fbc659ea88b2882845d80ef7`，`review/p2_adapter_b_20261212/` | `sources/ble_420ms_pilot2_runtime_serial.py` |
| `ble_420ms_pilot2_runtime_ble.py` | `3370c007a24e5557873c60e8e6ad31582ccaf91415cd92791de313d9a7f40cdb` | 同上（B 证据分支） | `sources/ble_420ms_pilot2_runtime_ble.py` |
| `ble_420ms_pilot2_runtime_load.py` | `81ff14f8d05d1a0e24d786ca521b7bcd6abb528b04e51d1f549afe9b38fd3a39` | 同上（B 证据分支） | `sources/ble_420ms_pilot2_runtime_load.py` |

C 测试不导入：

```text
ble_420ms_pilot2_transports.py
ble_420ms_pilot2_runtime.py
pyserial / bleak / ESP-IDF
```

## 3. 复现命令

在包含 `test_ble_420ms_pilot2_c_integration.py` 和 `sources/` 的目录执行：

```bash
PYTHONPATH="$PWD/sources" python3 -m unittest \
  test_ble_420ms_pilot2_c_integration -v
```

本次重放：

```text
4/4 PASS
log: p2_adapter_c_dependency_replay.log
log SHA256: 12ad19efe12d38075335c9711e89dc591e035ea8e0042a1f9b7584dd8c3d4a46
```

`sha256sum -c SHA256SUMS` 覆盖测试、报告、日志、快照和本文件。
