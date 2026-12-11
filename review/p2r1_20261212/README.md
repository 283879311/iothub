# P2-R1 Host 实施复核包（2026-12-12）

> 状态：PENDING_REVIEW
> 范围：BLE-420MS Pilot-2 orchestrator R1-01～R1-06 修正与纯 Host 测试。
> 未实现 Runtime Adapter；未连接设备、未打开串口、未调用 BLE、未构建、未烧录。
> 本分支仅供复核，不合并 `main`。

## 文件

```text
ble_420ms_pilot2_orchestrator.py        d3b5b819…885faadf
test_ble_420ms_pilot2_integration.py    1e1fedd0…190adf4e
ble_420ms_pilot2_p2r1_report.md         55c4a990…5e0fad
ble_420ms_pilot2_p2r1_host_20261212.log b28508ef…77e25bc0
ble_420ms_pilot2_policy_20261212.log    3a56dd71…653d8e2
```

`SHA256SUMS` 可用 `sha256sum -c SHA256SUMS` 复核。

## 复核入口

orchestrator：

```text
run                 110
_primary            140
_wait_baseline      206
_run_load           245
_run_commands       269
_final_load_check   330
_operator_end       346
_post_check         367
_cleanup            414
_finalize           437
_final_status       488
_window_ok          496
_base_result        504
```

测试包含原 12 项集成场景 + 16 项新增边界；策略测试 35/35 继续通过。
日志为本次执行原始输出。

## 边界

- 本轮为 fake 驱动，不证明真实线程退出顺序、`fence_window` 阻塞语义或真实 GATT 时间戳。
- Manifest 组装、bundle hash、串口 gen 过滤与 PREPARE 偏移尚未实现（P2-ADAPTER）。
- `PILOT_THRESHOLD` 未冻结；Pilot-2 / Formal 均未授权。
