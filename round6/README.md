# DP-07 真机验收证据包（脱敏）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`
- 部署镜像：`1.3-ae607a1f-dirty` / `build_sha 7c370682c` / BIN 1,183,552 B / SHA-256 `c5c14bee…`
- 源码：第五轮 `15930a89a` 对应本地源码 + DP-07 增量（生产源码仅 `main/mqtt.c`）；独立目录构建；原工作区/生产源码/文档未改；未合 main
- 说明：本目录为 DP-07 本轮脱敏证据；不含凭据、token、设备 MAC、SSID、STA IP、网关、NVS 或固件镜像。前五轮证据保留在证据分支根目录及 `round2/`–`round5/`。

## 结果摘要

| 阶段 | 结果 | 摘要 |
|---|---|---|
| 构建/烧录/启动 | **PASS** | 修正构建元数据后版本串 `1.3-ae607a1f-dirty`；ELF `7c370682c`；BIN `c5c14bee…`；app-only `0x10000` 保留 NVS，写入校验通过；70s 启动干净，TB `21883` 连接 |
| Host/Contract | **PASS** | `PASS DP-07 Host ThingsBoard RPC wrapper`；`cmd_context`/`config_validate`/`data_pipe`/`uart_config`/`gateway`/`mqtt_event_guard`/`mqtt_restart_guard`/`sta_dns_plan`/`contracts` 全部 PASS |
| 只读基准（TB wrapper） | **PASS** | TB selfhost 设备（UUID `852c8810-c890-11f1-9a00-67dba22715ad`，凭据=本地环境）；`device.info`、`config.get`（显式 `datapipe`/`uart`）、`uart.runtime` 均 HTTP 200，内部字符串 id 原样回显，响应主题 `v1/devices/me/rpc/response/<后缀>` 与业务 id 独立；无重启 |
| 路由即时生效 | **PASS** | TB wrapper `config.set` 数值 id 72 → `2/1/2`，saved/effective 一致、`loopback=false`、`mqtt_exclusive=false`，无重启；UART1→BLE 64B / BLE→UART1 64B / MQTT→BLE 96B 逐字节精确且未选端 0 额外字节；恢复 `2/5/2` 并回读，共享属性清理为空 |
| UART 远程改参 | **PASS** | TB wrapper 改 19200 8N1 返回 `effect=reboot/saved=true/applied=false/restart_required=true`；串口响应先于重启；重连后 saved/active=19200 8N1、TB 回读、双向 128B 精确；重复同配置 `effect=none` 无重启；恢复 115200 8N1 后 saved/active、路由、MQTT、网络与快照一致，双向 128B 精确 |
| 兼容/4096B/并发 | **PASS** | BLE v1 原生正常；自定义 `iothub/rpc` 原生 v1 正常、包装形状被 `unsupported_version` 拒绝；六方向 4096B 逐字节精确；E01A/E01B 各 50 轮、各 90,000B 零失败，管理命令 20/20 成功 |
| 共享属性/恢复 TB | **PASS** | 历史 shared attr 在恢复 TB 后 0 字节未转发；实时 96B 精确转发；清理后共享属性空；最终 TB/UART/路由/网络与基线一致，无重启；恢复后 TB wrapper 回读正常 |
| BLE 单连接稳定性 | **PASS** | 当前镜像单一物理 BLE 连接 **600s**：60s 静默、64B/s 连续流 239 样本/15296B 精确、4/4 4096B 样本精确、管理命令 7/7 成功、计划断开，无意外断链/重连/重启 |

## 说明与限制

- 真实 TB REST twoway 对原始 v1 顶层请求返回平台 HTTP 500（Jackson 错误，命令未到设备）；原生 TB MQTT v1 由 Host 注入 MQTT 层覆盖，真机覆盖平台 wrapper 路径。
- 当前镜像 BLE 单连接稳定性执行 600s；第五轮 15930a89a 的 1800s 长稳结果不在本轮重复声明，见证据分支 `round5/`。
- 隔离构建目录初版移除 `.git` 导致版本串 `1.3-unknown`；补回同一 git 元数据后重建并重新烧录，最终验收镜像版本串为 `1.3-ae607a1f-dirty`（旧镜像未执行设备功能测试）。
- 测试脚本自身两次首跑错误（TB 共享属性清理端点错误、恢复后 uptime 断言基准错误）已修正并重跑；设备未受错误脚本副作用影响，最终路由/共享属性/配置已核验。

## 文件

`firmware_r6_manifest.json`、`port_probe.txt`、`phase_a_r6_flash_write.txt`、`phase_a_r6_boot_ok.txt`、`phase_1_host_dp07_rpc.log`、`phase_1_host_regression.log`、`phase_1_build_corrected.log`、`phase_2_tb_readonly_baseline.jsonl`、`phase_3_routes.jsonl`、`phase_4_uart_remote.jsonl`、`phase_5_custom_rpc_4096.jsonl`、`phase_5_concurrency.jsonl`、`phase_6_tb_restore_history.jsonl`、`phase_7_ble_stability.jsonl`、`phase_8_final_verify.jsonl`、`phase_r6_serial_events.txt`、`result_summary.json`、`SHA256SUMS`。
