# DP-07A 真机验收证据包（脱敏，含首失败）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`
- 部署镜像：`1.3-83c1291c-dirty` / `build_sha a34988d29` / BIN 1,183,872 B / SHA-256 `6cc81cdb…`
- 源码：PR #13 `83c1291ce8cbf220a82c8efc44630fc01e6d1e10` 干净隔离克隆 + `DP-07A-on-83c1291c.patch`；原工作区和 PR #13 未改；未提交生产源码或文档
- 说明：本目录为 DP-07A 本轮脱敏证据；不含凭据、token、设备 MAC、SSID、STA IP、网关、NVS 或固件镜像。前六轮证据保留在证据分支根目录及 `round2/`–`round6/`。

## 结论：**FAIL / TEST_PENDING（首失败即停）**

| 阶段 | 结果 | 摘要 |
|---|---|---|
| Host/Contract | **PASS** | required 全部 RC=0，含网关新增两条 DP-07A PASS；extra 回归全部 PASS |
| 构建/烧录/启动 | **PASS** | 版本 `1.3-83c1291c-dirty` / `a34988d29`；BIN +320 B；IRAM 0、DRAM +24 B；app-only 烧录、启动与 MQTT 正常 |
| F05/F06 | **PASS** | F05 UART/BLE 切换各 3/3；F06 断链/取消重订阅各 3/3 |
| CR-01 | **PASS** | 立即取消订阅旧 BLE 0 B；前缀后取消旧续发 0 B；断链重连旧续发 0 B；UART1 旧 4096 B 逐次完整；新 128 B 两端正确；Host 精确分片用例 PASS |
| CR-02 空闲/其他来源/突发/快速切回 | **PASS（重测）** | 空闲切换首条 128 B 各 3/3；仅改其他来源 728 B 3/3 全保留；突发切换 3/3；快速切回 3/3。首轮失败为脚本限频/未排空，原始记录保留 |
| CR-02 UART1→MQTT 4096 B | **PASS** | paced 10/10 逐字节一致 |
| CR-02 UART1→BLE 4096 B | **FAIL** | **第 0 轮仅收到 3856/4096 B（first_diff=3840，8.606 s 超时）**；设备 `queue full (port 0)` 丢弃 120+120=240 B；`pipe[0] overrun +240`、`pipe[1] tx +40720`；其余 9 轮通过 |
| 三路并发 E01 | **NOT_RUN** | 按首失败即停约定未执行 |
| 最终恢复 | **PASS** | TB `tb_selfhost:21883`、UART 115200 8N1、路由 2/5/2、网络字段与基线一致、共享属性空、无重启、TB telemetry 2.3 s |

## 首失败
- 场景：`phase_d_cr02_retest.jsonl` `CR02_UART1_TO_BLE_4096` round 0。
- 发送 4096 B，BLE 收到 3856 B（33 条通知），`first_diff=3840`，耗时 8.606 s（8 s 超时窗口）。
- 设备串口 695482 ms：`W data_pipe: queue full (port 0), dropped 120 byte(s)` 两次（合计 240 B）。
- 同一窗口 pipe 差值：`pipe[0] overrun +240`、`pipe[1] tx +40720`（应 40960）、`pipe[1] drop 0`、`busy_timeout 0`；后续 9 轮 4096 B 全部正确。
- 连续无间隔 10×4096 B UART→MQTT 观察：仅受理 12123/40960 B，238 次 queue full / 28837 B overrun（保留为容量观察，不等同于 paced 回归判据）。

## 说明
- 首次 attempt1 的失败（脚本违反 BLE 200 ms 命令限频、旧 MQTT 聚合尾包未排空、连续 40KB 突发判据过高）已保留在 `phase_d_cr02_attempt1_*`；重测修正脚本后仍发现上述 UART1→BLE 首轮真实失败。
- 启动日志发现既有 core dump 分区内容 26,272 B（未清空分区）；本轮无 panic/WDT/Guru。
- 原生产源码/文档/`main` 未改；设备已恢复并核验基线。

## 文件
`firmware_r7_manifest.json`、`port_probe.txt`、`phase_a_flash_write.txt`、`phase_a_boot_ok.txt`、`phase_a_pre_config.jsonl`、`phase_a_post_flash.jsonl`、`phase_0_host_required.log`、`phase_0_host_extra.log`、`phase_0_build_summary.txt`、`phase_0_size_new.log`、`phase_0_size_old.log`、`phase_b_f05_f06.jsonl`、`phase_c_cr01.jsonl`、`phase_d_cr02_attempt1_raw.jsonl`、`phase_d_cr02_retest.jsonl`、`phase_e_final_state.jsonl`、`phase_serial_events.txt`、`phase_serial_summary.json`、`result_summary.json`、`SHA256SUMS`。
