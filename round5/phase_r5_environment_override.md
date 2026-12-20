# DP-06B 主机连接参数与原始触发条件覆盖记录（2026-12-20）

## 1. 初始环境差异（Run1）

- 第二轮复现参照：BlueZ 初始参数 `itvl=45ms lat=0 sup=420ms`，旧策略 out of policy 发起参数更新请求，约 40s 后 `0x222` 断链。
- 第一轮 30 分钟测试（Run1，`phase_r5_long_session.jsonl`）主机实际初始参数为 `itvl_us=50000 lat=0 sup=6000ms`；设备日志无 `conn params: status=` 更新事件、无 `0x222`。`bluetoothctl remove` 与适配器 `power off/on` 均未改变该参数。
- 根因：主机内核存在之前专项通过 `MGMT_OP_LOAD_CONN_PARAM` 写入的 per-peer 参数（30–50ms / 0 / 6000ms）；适配器 close 不清除，只有释放 `hdev`（驱动 unbind/rebind 等）才清除。

## 2. 主机清理与原始触发条件复验（Run2）

- 在用户确认主机仅有蓝牙鼠标后，root 侧执行 `btusb` unbind/bind（接口 `1-10:1.0`），释放并重新绑定控制器；鼠标随后自动重连。
- 重新探测（`phase_r5_host_param_probe_after_btusb_rebind.jsonl`、`phase_r5_after_btusb_rebind_policy.txt`）：设备建链日志恢复为 **`conn params policy: central-led conn=0 itvl_us=45000 lat=0 sup=420ms`**，与第二轮参考一致。
- 随后在同一 45/420 初始参数下完成第二次 30 分钟单一 BLE 物理连接验收（`phase_r5_long_session_run2.jsonl`）：
  - 设备连接 `duration_ms=1806706`（1806.706 s），主机 t_zero 至计划断开 1802.342 s；计划断开 reason `0x213`；
  - 60 s 静默后通信正常；1–11 min 598×64 B = 38,272 B 持续通知逐字节一致、598 条通知、597 s 无 GATT 命令；
  - 11–30 min 22/22 管理命令成功（数据发送期间 9 次全部成功，最大延迟 1146.2 ms）；11/11 4096 B 样本逐字节一致；无意外断链/重连/重启、无 idle terminate；
  - 串口统计增量 `pipe[0] rx = pipe[1] tx = 83328 B`、`drop=0 busy_timeout=0`，`ble_tx deferred+27 partial+17 resumed+27`。
- 结论：DP-06B 原 45/420 触发条件已直接覆盖，30 分钟长连接稳定性通过；D3 可进入评测闭环（最终以复核结论为准）。Run1 的 50/6000 环境覆盖记录保留作为历史证据。
