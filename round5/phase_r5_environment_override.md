# DP-06B 主机连接参数环境差异（2026-12-20）

- 第二轮复现参照（`round2/ble_40s_timeout_observation.txt`）：BlueZ 初始参数 `itvl=45ms lat=0 sup=420ms`，旧策略判定 out of policy 并发起参数更新请求，约 40s 后 `0x222` 断链。
- 本轮实际主机（同一 `hci0`，BlueZ 5.72，kernel 7.0.0-44-generic）：设备日志每次建链均为 `conn params policy: central-led conn=0 itvl_us=50000 lat=0 sup=6000ms`；未出现 `conn params: status=` 更新事件或 `0x222`。
- 尝试主机侧 `bluetoothctl remove` 清除该设备 BlueZ 缓存后重新探测（`phase_r5_host_param_probe.jsonl`），设备仍记录 `itvl_us=50000 lat=0 sup=6000ms`。
- 主机当时另有活动 LE 连接（设备与身份未在证据中记录），未擅自 reset/重启 `hci0`，因此未能恢复 `45ms/0/420ms` 初始条件。
- 结论：30 分钟长连接稳定性在当前 `50ms/0/6000ms` 初始参数下通过；第二轮 `45ms/0/420ms` 原始触发条件在本轮主机状态下 **NOT_COVERED**，不得据此宣称已直接复现并关闭原触发窗口。建议后续在可重置的 BlueZ 主机上按默认 45/420 参数补一次长连接复验。
