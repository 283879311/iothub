# P2-D-HOST1 输入依赖基线

> 状态：PENDING_REVIEW
> 范围：纯 Host 的 Manifest builder + Pilot runner 及 Fake Runtime 测试。

## 1. 运行环境

```text
Python  3.12.3
Platform linux x86_64
pyserial 3.5（仅环境存在；本批测试不 import serial）
bleak   MISSING（本批不 import bleak）
```

## 2. 输入模块

| 模块 | SHA256 | 来源 |
|---|---|---|
| `ble_420ms_pilot2_orchestrator.py` | `e8edd2342ad26bff88ead5fa06c50eb9088af965e318d93390e85cbf127ddbcd` | P2-R1-FIX5 Host 最终验收 |
| `ble_420ms_pilot2_policy.py` | `805953b3794bc7aef7c89844801752c2b69f6a9638ed0e83760ed5aa382000c6` | P2-R1 以来未修改 |
| `ble_420ms_pilot2_windows.py` | `90f1354f282fe1bfd1e39e4e6a7ee685d9853e434b9bd2517ede9dd8e06bbcc7` | P2-ADAPTER-A REVIEW_PASS |
| `ble_420ms_pilot2_logparse.py` | `6636d239e306e188bcd7ac9c6a9c1732710dbe47d11a46d0b194b27b7ff3693a` | P2-ADAPTER-A REVIEW_PASS |
| `ble_420ms_pilot2_runtime_serial.py` | `06523219dd1d0f1f0be1c37e4bcc72edb291df324cf1eab285312f2570bd869d` | B evidence `4f63ddcf` |
| `ble_420ms_pilot2_runtime_ble.py` | `3370c007a24e5557873c60e8e6ad31582ccaf91415cd92791de313d9a7f40cdb` | B evidence `4f63ddcf` |
| `ble_420ms_pilot2_runtime_load.py` | `81ff14f8d05d1a0e24d786ca521b7bcd6abb528b04e51d1f549afe9b38fd3a39` | B evidence `4f63ddcf` |
| `ble_420ms_pilot2_runtime.py` | `c3ba6ac92072eb1e1ae1ef5024e9297ad8021f9a4cceafc3c1d47d33887d723b` | B evidence `4f63ddcf` |
| `ble_420ms_pilot2_manifest.py` | `512d3da22238389db19797b1003ee93e5b40cf13e57e6c00d61168f2783aaef7` | 本批新增（H3 收敛） |
| `ble_420ms_pilot2_pilot.py` | `4d89fbc0f9c6b8a848d7b21ea6d224468a536945aebf63cc8d4726fe4a4944ad` | 本批新增 |
| `support/test_ble_420ms_pilot2_c_integration.py` | `75fae89ddcb4db2ab01368038e5f7c2d2d7ed397d530bc8a906b135223c4be3e` | C evidence `d0c9ed6` |

`support/` 仅提供 C 阶段 Fake Runtime 类给 Pilot 测试复用，不是产品代码。

## 3. 复现命令

在包含两个测试文件和 `sources/`、`support/` 的目录执行：

```bash
PYTHONPATH="$PWD/sources:$PWD/support" python3 -m unittest \
  test_ble_420ms_pilot2_manifest test_ble_420ms_pilot2_pilot -v
```

H3 增量重放（临时空目录，仅经 `PYTHONPATH` 引用 `sources/` 与 `support/`，
确认导入的是快照而非包根同名文件；只执行 manifest 测试，未重跑 Pilot
runner / C 的 600 命令测试）：

```text
12/12 PASS
log: p2_d_host1_replay.log
log SHA256: 7f88bb2c7045fbde0960504385a416fdb4b158c7489966efb89726a7a7b234ba
```

测试不 import pyserial/bleak，也不访问设备、串口或 BLE。
