# DP-05 第二轮真机验收证据包（脱敏）

- 日期：2026-12-19（晚）
- 设备：`IotHub-C8E4`
- 部署镜像：`1.3-ae607a1f` / `build_sha 3eda2ed64` / BIN SHA-256 `59bb4a29…`
- 源码：`fix/dp05-dhcp-dns-20261219 @ ae607a1ffdff50f2bf6cc646704c36a05be1ec00`（`3f7e9f55` + cherry-pick `e9c42d85`，保留原提交、未合 main；`main` 仍为 `bab82b4e`）
- 说明：第一轮失败记录保留在本证据分支根目录；本目录为第二轮追加脱敏证据，不含口令/token/MAC/SSID/STA IP/网关/NVS。token 不落盘、不输出。

## 结果摘要

| 阶段 | 结果 | 摘要 |
|---|---|---|
| A | **PASS** | `1.3-ae607a1f/3eda2ed64`，DHCP/Wi-Fi/GOT_IP、MQTT TB 21883 连接，70 秒无异常重启；UART/路由保持 |
| B | **PARTIAL/FAIL** | 六向 20/256/600×10 共 180 轮 PASS；B01-7..12、MQTT RPC 改路由 PASS；BLE↔MQTT 1024/2048/4096 PASS；MQTT→UART 4096 FAIL；UART→MQTT 4096 间歇 FAIL |
| C | **PASS** | C01-2/4/6 经 MQTT RPC 改参、重启、驱动回读、双向 64 B 数据 PASS；C01-restore PASS |
| D | **PARTIAL** | 自定义 MQTT down 600/1024/2048 PASS、4096 FAIL；up 20..2048 PASS、4096 FAIL；二进制/RPC 隔离/RPC 改路由 PASS；TB live shared 128/600 PASS、telemetry up PASS、historical ignored PASS；TB v1 RPC `NOT_COVERED` |
| E | **FAIL/PARTIAL** | E01A 第 29 轮 MQTT 上行 824 B（期望 600 B）失败，E01B 50/50 PASS；E02 三通道拥塞允许丢弃、恢复均 PASS，内部队列计数 `NOT_COVERED` |
| F | **PARTIAL/FAIL** | F01 BLE 3/3 PASS、UART 0/3 FAIL；F02 BLE 隔离复测 PASS；F05 判据 PASS；F07 复测 15/15 PASS；F08 PASS；F06/F10 `NOT_COVERED`；F09 由 C 覆盖 |
| G | **PASS/RESTORE + OBSERVATION** | 原 MQTT 21883/原 token、UART 115200 8N1、路由 2/5/2、loopback=false 恢复并核验；TB 测试共享属性清理；在线观察见下 |

10-minute observation summary: {"event": "observation_summary", "duration_s": 600, "tb_polls": 40, "tb_all_200": true, "tb_latest_first_ms": 1797695348354, "tb_latest_last_ms": 1797695938390, "tb_ts_monotonic": true, "tb_max_gap_ms": 20074, "tb_continuous_ok": true, "ble_samples": 10, "ble_all_ok": true, "ble_uptime_monotonic": true, "reset_reasons": ["software"], "mqtt_connected_all": true, "network_connected_all": true, "ok": true, "ts": "2026-12-19T23:59:09+0800"}

## 主要缺陷（待后续修复，不改生产源码）

- **D1**：`MQTT→UART` 单条 4096 B 在 UART TX ring（2048 B）满时按 `main/uart.c:314-319` 返回 `ESP_ERR_NO_MEM`，`main/data_pipe.c:262-265` 计为 dropped，实收 2560–3072/4096；影响 B02E/D01/F01/F05 旧目标。
- **D2**：`UART→MQTT` 连续/分片 4096 B 出现末 256 B 丢失/损坏（重复测试 6/10 失败，首差 3840）；`main/mqtt.c:561-589 app_mqtt_dataplane_write` 在 `s_dp_flushing` 与剩余空间不足时返回 `off=0` 丢弃整块；E01A 第 29 轮 824 B（期望 600 B）落在同区域。
- **D3**：BLE 连接在连接后约 40.0 秒断开（连接参数更新过程超时 `reason=0x222`，主机默认 sup=420ms < 固件策略 4000ms）；测试通过周期性重连规避。
- **D4**：ThingsBoard 标准 REST RPC 包装无法透传原始 v1 envelope（raw v1 返回 HTTP 500；method/params 被固件回 `unsupported_version`）；TB v1 RPC 配置 `NOT_COVERED`；demo.thingsboard.io:1883 从测试网络不可达（设备 transport connect 32774；主机 TCP 1883 同样不通）。

## 文件

- `firmware_r2_manifest.json`、`phase_a_r2_boot_ok.txt`：镜像/启动身份与脱敏启动摘要
- `phase_b_r2_results.json`、`phase_b_r2_rounds.jsonl`、`phase_b_extended_debug.jsonl`、`ble_40s_timeout_observation.txt`
- `phase_c_r2_results.json`、`phase_d1_r2_results.json`、`phase_d2_r2_results.json`
- `phase_e_r2_results.json`、`phase_e1_rounds.jsonl`
- `phase_f_r2_results.json`、`phase_f_r2_events.jsonl`
- `phase_g_r2_restore.json`、`phase_g_r2_observation.json`
- `result_summary.json`、`SHA256SUMS`
