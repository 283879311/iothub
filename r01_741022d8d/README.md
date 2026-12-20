# R-01 UART 运行态统计真机验收（脱敏）

- 日期：2026-12-21
- 基线：`main@244855277e24b3b0d52ff95cb449ab925d283587`
- 设备：`IotHub-C8E4`
- 候选：`1.3-24485527-dirty` / `build_sha=741022d8d` / BIN 1,184,160 B / SHA-256 `3601a1c0…`
- 刷写：仅应用分区 `0x10000`；NVS、bootloader、分区表、otadata 未重写；仅临时修改路由位图，TB/Wi-Fi/UART 配置保持并恢复。

## 结论：**R-01 真机验收通过（HOST_PASS / BUILD_PASS / DEVICE_PASS）。**

| 阶段 | 结果 | 摘要 |
|---|---|---|
| A 身份/备份/刷写 | PASS | 预刷 RC `1cb358125` 身份与配置确认；app-only 刷入候选校验通过；NVS 配置/TB/UART/网络保留；新镜像身份 `1.3-24485527-dirty/741022d8d`；启动计数 0/0 |
| B 双入口静默查询 | PASS | BLE/TB `uart.runtime` 3 组快照一致，静默期计数及最后发送字段稳定 |
| C UART1→BLE | PASS | 1/64/600/4096 B 字节完整，tail/未选端 0；rx_sequence 增量 1/1/7/47，tx 不变 |
| D BLE→UART 与直写 | PASS | 转发 64 B 与 `uart.send` text/hex 均逐字节一致；tx_sequence 每次 +1；长度、编码、预览、时间一致 |
| E 交替+并发查询 | PASS | 4 转发+4 直写交替共 240 B 完整；tx 39→47、rx 稳定；70 快照（含 51 个 TB 并发进度快照）无字段交叉/坏快照 |
| F MQTT 独占拒绝直写 | PASS | 路由 0/0/1 mqtt_exclusive=true；`uart.send` 返回 `guard_rejected`；UART 0 输出，BLE/TB 统计完全不变 |
| G 恢复+120 s 观察 | PASS | 恢复 2/5/2；121.363 s 观察 12/12 TB 遥测、6/6 BLE 状态；无重启/断链；最终镜像/UART/路由/TB/网络/属性一致，计数稳定 276/47 |

## 验收说明
- `rx_sequence` 按驱动非空读取次数：1 B 增量 1；大包增量远小于字节数（4096 B 增量 47），非发送次数或字节数。
- `tx_sequence` 仅在驱动成功接受正长度时递增；真机短写/零写入/精确线程交接无法稳定构造，Host 注入覆盖见 `host_build/`。
- B 阶段最终干净轮起点计数非零来自此前 harness 尝试（同一启动段）；Stage A 刷后起始计数 0/0，所有轮次按相对增量核对。
- 未操作 Wi-Fi、未擦除 NVS、未改 TB/UART 配置；最终设备保留候选镜像与基线配置。

## 目录
`host_build/`（交付校验、补丁/构建镜像/资源、6/6 与 23/23 Host 日志）、`device/`（A–G 控制/原始收发字节/分段/查询快照/串口事件、脚本尝试1–4归档）、测试脚本归档于 `test/dp05-device-acceptance` 的 `tools/dp05_acceptance/r01_741022d8d/`；本证据包包含 `candidate_manifest.json`、`result_summary.json`、`SHA256SUMS`。候选镜像二进制不在证据包内，单独保留在 `/tmp/dp07-r01-candidate-741022d8d/iothub.bin`。
