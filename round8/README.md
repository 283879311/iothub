# DP-07A R2 真机验收证据包（脱敏）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`
- 部署镜像：`1.3-83c1291c-dirty` / `build_sha d6e3ffbab` / BIN 1,184,000 B / SHA-256 `f8a17e04…`
- 源码：PR #13 `83c1291ce8cbf220a82c8efc44630fc01e6d1e10` 干净隔离克隆 + 累计补丁 `DP-07A-R2-on-83c1291c.patch`；原工作区/PR #13/生产源码/文档未改
- 说明：本目录为 DP-07A R2 脱敏证据；不含凭据、token、设备 MAC、SSID、STA IP、网关、NVS 或固件镜像。R1 失败证据保留在 `round7/`。

## 结论：**PASS（本轮 R2 真机验收通过）**

| 阶段 | 结果 | 摘要 |
|---|---|---|
| Host/Contract | **PASS** | required 全部 RC=0，含新增 `PASS UART 120 B short reads, 4096 B BLE, timed tail and partial cutovers`；extra 全部 PASS |
| 构建/烧录/启动 | **PASS** | 版本/ELF `d6e3ffbab`；较 R1 BIN +128 B、DRAM/IRAM +0、无新增任务；app-only 0x10000 保留 NVS，启动与 MQTT 正常 |
| **优先 UART1→BLE 4096 B** | **PASS** | 3 组×10 轮（组间重连/重订阅，首轮计入）30/30 逐字节一致；MTU 256、每轮 32 通知(253+3 B)；权威快照 `rx=122880 tx=122880`、`overrun=0`、BLE `drop=0`、`busy_timeout=0`、`peak=5` |
| CR-02 | **PASS** | 空闲首条 128 B 3/3；仅改其他来源 728 B 3/3；突发切换 3/3；快速切回 3/3；paced UART1→BLE 10/10、UART1→MQTT 10/10；窗口 `rx=81920`、`overrun=0`、BLE/MQTT `drop=0`、`busy_timeout=0` |
| CR-01 | **PASS** | 立即取消/前缀后取消/断链重连各 3/3；旧 BLE 0 B；UART1 旧 4096 B 完整；新 128 B 两端正确；Host 精确分片用例 PASS |
| F05/F06 | **PASS** | F05 UART/BLE 切换各 3/3；F06 断链/取消重订阅各 3/3 |
| E01A/B | **PASS** | 各 50 轮、各 90,000 B 零失败；管理命令各 10/10（最大 813.6/715.1 ms） |
| 最终恢复 | **PASS** | TB `tb_selfhost:21883`、UART 115200 8N1、路由 2/5/2、网络基线一致、共享属性空、无重启、TB telemetry 3.4 s，`overall_ok=true` |

## 说明
- 首版 priority 脚本取到运行中旧快照导致统计断言误报；串口权威周期快照 181722 ms 证实 30 轮合计 `rx=122880/tx=122880`、`overrun=0`、`drop=0`、`busy_timeout=0`。原始记录与补充 stats 均保留。
- Host 覆盖精确短读、延迟消费、半块切换和计时回绕；真机黑盒覆盖订阅/断链切换及路由切换边界。
- 启动日志发现既有 coredump 分区内容 26,272 B（未清空分区）；本轮无 panic/WDT/Guru/notify failed/queue full/rate limited。
- 连续 40 KiB 无间隔突发未在 R2 重复（R1 观察保留在 `round7/`）；R2 以 paced 4096 B 和优先 3×10 轮验证。

## 文件
`firmware_r8_manifest.json`、`port_probe.txt`、`phase_a_flash_write.txt`、`phase_a_boot_ok.txt`、`phase_a_pre_config.jsonl`、`phase_a_post_flash.jsonl`、`phase_0_host_required.log`、`phase_0_host_extra.log`、`phase_0_build_summary.txt`、`phase_0_size_new.log`、`phase_0_size_prev_dp07a_r1.log`、`phase_0_size_dp07.log`、`phase_b_priority_u2b.jsonl`、`phase_b_priority_u2b_stats.jsonl`、`phase_c_f05_f06.jsonl`、`phase_c_cr01.jsonl`、`phase_d_cr02.jsonl`、`phase_d_cr02_idle_other.jsonl`、`phase_e_concurrency.jsonl`、`phase_f_final_state.jsonl`、`phase_serial_events.txt`、`phase_serial_summary.json`、`result_summary.json`、`SHA256SUMS`。
