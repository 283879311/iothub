# DP-05 第五轮 / DP-06B 真机验收证据包（脱敏）

- 日期：2026-12-20 上午
- 设备：`IotHub-C8E4`
- 部署镜像：`1.3-ae607a1f-dirty` / `build_sha 15930a89a` / BIN 1,183,552 B / SHA-256 `19f0c15e…`
- 源码：`ae607a1f` + 本地未提交 DP-05AB/DP-06A/DP-06B 增量补丁；原工作区/生产源码未改；未合 main
- 说明：本目录为 DP-06B 追加脱敏证据，不含凭据/token/设备 MAC/SSID/STA IP/网关/NVS；前四轮证据保留在证据分支根目录及 `round2/`–`round4/`。

## 结果摘要

| 阶段 | 结果 | 摘要 |
|---|---|---|
| A | **PASS** | 身份 `1.3-ae607a1f-dirty/15930a89a`，DHCP/GOT_IP、TB 21883 连接；70 s 启动干净；原配置（路由 2/5/2、UART 115200 8N1、TB 参数）保持 |
| D3 长连接（Run1：50/6000） | **PASS（环境覆盖记录）** | 同一物理 BLE 连接：宿主 t_zero 至计划断开 **1802.975 s**（设备 `duration_ms=1808355`）；598×64 B 精确、22/22 管理命令成功（最大 1813.8 ms）、11/11 4096 B 精确；无意外断链/重启 |
| D3 长连接（Run2：45/420 原始条件） | **PASS** | 主机 `btusb` unbind/bind 清除 per-peer 参数后初始参数恢复 **`itvl_us=45000 lat=0 sup=420ms`**；同一物理连接设备 `duration_ms=1806706`（宿主 t_zero **1802.342 s**）；60 s 静默正常；598×64 B 精确（598 条通知、597 s 无 GATT 命令）；22/22 管理命令成功（最大 1146.2 ms，9 次发送中并发全部成功）；11/11 4096 B 精确；计划断开 `0x213`；无 idle terminate/意外断链/重连/重启 |
| 数据/串口统计 | **PASS** | `pipe[0] rx=pipe[1] tx=83328=38272+11×4096`，`pipe[1] drop=0 busy_timeout=0`；`ble_tx deferred=53 partial=25 resumed=53`；无 `notify failed`/`msys out of mbufs`/`queue full`/Guru/WDT |
| 配置恢复/复核 | **PASS** | 测试未改配置；post-session 与最终 `final_verify_r5` 均确认 TB selfhost 21883 connected、UART 115200 8N1、路由 2/5/2、loopback=false、网络选中字段未变、`ota_0 valid`、uptime 单调无复位 |
| **环境差异** | **NOT_COVERED（原触发条件）** | 当前主机初始连接参数为 `itvl_us=50000 lat=0 sup=6000ms`，第二轮参考为 `45ms/0/420ms`；`bluetoothctl remove` 缓存清除后仍为 50/6000；经确认主机仅有蓝牙鼠标后执行适配器 power off/on，参数仍为 50/6000；进一步发现主机 kernel 残留先前实验加载的 per-peer MGMT 连接参数（30–50ms/0/6000ms），当前用户无 root 权限清除。原始 45/420 触发窗口未直接复现，详见 `phase_r5_environment_override.md` |

## 说明

- 本次 `mqtt`/`uart`/路由/协议实现未改，测试保持原路由 2/5/2，仅通过 UART1→BLE 原始字节发送样本，未使用 BLE DATA 写入探针，未向 broker 注入测试命令。
- 主机栈：BlueZ 5.72、kernel 7.0.0-44-generic、bleak 3.0.2、paho-mqtt 2.1.0、pyserial 3.5；适配器/端口标识脱敏见 `host_env.txt`、`port_probe.txt`。
- 失败/环境尝试保留：`phase_r5_host_param_probe.jsonl`、`phase_r5_host_param_probe_after_power_cycle.jsonl`、`phase_r5_host_param_probe_after_btusb_rebind.jsonl`、`phase_r5_after_btusb_rebind_policy.txt`、`phase_r5_long_session_run2.jsonl`、`phase_r5_long_phase1_notifications_run2.jsonl`、`phase_r5_long_run2_stdout.log`、`phase_r5_diag_epochs_run2.json`、`phase_r5_serial_events_run2.txt`（移除 BlueZ 设备缓存后 50/6000）、`phase_r5_environment_override.md`；未自动重连或修改主机适配器状态。
- 文件：`firmware_r5_manifest.json`、`host_env.txt`、`phase_a_r5_pre_config.json`、`phase_a_r5_boot_ok.txt`、`phase_a_r5_status_a03.jsonl`、`phase_r5_long_session.jsonl`、`phase_r5_long_phase1_notifications.jsonl`、`phase_r5_long_stdout.log`、`phase_r5_diag_epochs.json`、`phase_r5_serial_events.txt`、`phase_r5_host_param_probe.jsonl`、`phase_r5_host_param_probe_after_power_cycle.jsonl`、`phase_r5_host_param_probe_after_btusb_rebind.jsonl`、`phase_r5_after_btusb_rebind_policy.txt`、`phase_r5_long_session_run2.jsonl`、`phase_r5_long_phase1_notifications_run2.jsonl`、`phase_r5_long_run2_stdout.log`、`phase_r5_diag_epochs_run2.json`、`phase_r5_serial_events_run2.txt`、`phase_r5_environment_override.md`、`phase_g_r5_final_state.jsonl`、`result_summary.json`、`SHA256SUMS`。
