# E02 尝试说明（脱敏）

- 最终结果：`phase_r3_e2.jsonl`（4 个子项均恢复、无旧字节、无重启；管理命令 during/after 均成功）。
- 尝试 1：`phase_r3_e2_attempt1_harness_accounting.jsonl`。测试脚本把 UART→BLE 已接收字节同时计入 received 与 old_tail，属脚本统计错误；设备和恢复结果正常，未作为最终证据。
- 尝试 2：`phase_r3_e2_attempt2_partial_gatt_error.jsonl`。UART→BLE 8192 B 突发期间，通过 BLE 发送 `device.status` 管理命令收到 GATT 错误 `Insufficient Resource`，脚本中止；同时设备串口出现 `bt_gatts: notify failed: rc=0x6` 与 `bt_gatts: msys out of mbufs (len=30)`（见 `phase_r3_serial_events.txt` 时间点约 718696–718716 ms）。该次记录归类为 BLE 资源不足缺陷 D5（压力期间管理命令间歇不可用），非恢复失败。
- 尝试 3：`phase_r3_e2_attempt3_partial_harness_error.jsonl` / `_stdout.log`。脚本在 `after` 快照失败后对 None 做大小比较触发 TypeError 中止，属测试脚本错误；设备随后已恢复路由并验证正常。
- 最终轮：上述两项脚本错误修正后完整执行；UART→BLE 突发本次全部接收且管理命令成功，但尝试 2 的 D5 记录保留，不作为通过覆盖。
