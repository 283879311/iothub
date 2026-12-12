# P2-ADAPTER-C 复核包

> 状态：HOST_IMPLEMENTED / TESTS_PASS / PENDING_REVIEW
> 范围：Orchestrator + Fake Runtime Host 集成验收。
> 未修改 A/B 已通过模块；未接触设备、串口、BLE；未构建、未烧录。

## ZIP

```text
p2_adapter_c_20261212.zip
SHA256 见 p2_adapter_c_20261212.zip.sha256
```

ZIP 内含测试、报告、DEPENDENCIES.md、7 个输入模块快照、SHA256SUMS
和全部回归/重放日志。同目录也保留未压缩文件，便于直接读取。

## 重点

- 600 命令 PASS 流程：唯一 request ID、延迟样本、gate/snapshot/version。
- SERIAL_ARM_FAILED：Reader 错误后 arm 失败，EVIDENCE_INCOMPLETE、commands=0、FAIL。
- LOAD_WORKER_JOIN_TIMEOUT：cleanup FAIL、最终 FAIL、Worker 存活时 store 不冻结。
- 输入依赖：DEPENDENCIES.md + sources/ + dependency replay 4/4 PASS。
