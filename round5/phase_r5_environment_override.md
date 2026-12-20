# DP-06B 主机连接参数环境差异（2026-12-20）

- 第二轮复现参照（`round2/ble_40s_timeout_observation.txt`）：BlueZ 初始参数 `itvl=45ms lat=0 sup=420ms`，旧策略判定 out of policy 并发起参数更新请求，约 40s 后 `0x222` 断链。
- 本轮实际主机（同一 `hci0`，BlueZ 5.72，kernel 7.0.0-44-generic）：设备日志每次建链均为 `conn params policy: central-led conn=0 itvl_us=50000 lat=0 sup=6000ms`；未出现 `conn params: status=` 更新事件或 `0x222`。
- 主机侧 `bluetoothctl remove` 清除该设备 BlueZ 缓存后重新探测，仍记录 `itvl_us=50000 lat=0 sup=6000ms`（`phase_r5_host_param_probe_after_remove_stdout.log`）。
- 经确认主机侧仅有蓝牙鼠标后，执行适配器 power off/on 并重新探测（`phase_r5_host_param_probe_after_power_cycle.jsonl`、`phase_r5_after_power_cycle_policy.txt`）：设备仍记录 `itvl_us=50000 lat=0 sup=6000ms`。
- 进一步检查发现主机 shell history 曾于先前专项执行 `mgmt_load_connparam.py <mac> ...` 加载 per-peer 连接参数（interval 24–40 units = 30–50 ms、latency 0、supervision 600 units = 6000 ms），与当前设备日志吻合；该内核侧 per-peer 参数在 BlueZ 设备删除与适配器 power off/on 后仍生效。当前用户无 root 权限（sudo 需密码，HCI mgmt 控制 socket 权限不足），未在主机上强制清除/修改内核 per-peer 参数。
- 结论：30 分钟长连接稳定性在当前 `50ms/0/6000ms` 初始参数下通过；第二轮 `45ms/0/420ms` 原始触发条件在本轮主机状态下 **NOT_COVERED**，不得据此宣称已直接复现并关闭原触发窗口。后续需由具备主机 root 权限者清除该 per-peer MGMT 参数（`MGMT_OP_LOAD_CONN_PARAM`）或重启主机以恢复默认 `45ms/0/420ms` 后再补做长连接复验。
