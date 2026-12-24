# 交接给 Codex：T4 小程序自检 #4 `network.scan` timeout（2026-12-21）

## 运行事实

- 报告时间：2026-12-21 16:43:42.379
- 设备：`IotHubBLE-C8E4`（Android BLE MAC 已脱敏）
- 固件：`1.3-24485527-dirty` / `build_sha 741022d8d`（R-01/R-03 复用镜像）
- 环境：Android 17 / 微信 8.0.81 / 会话 #4
- 结果：#1–#3 PASS；#4 `10 次 network.scan` 第 1 次 timeout（115438ms，P1）；随后链路不可用，P0 多项 NOT_RUN/INCOMPLETE；T4 不可签收。
- 报文留档：9 条（序号 29–37），tx ids `15,16,17,18,19`，rx ids `15,16,17,18`；**tx 19 无配对 rx**。

## 已确认（报告 + 源码核对）

- 对应关系：id 15 = 断开重连恢复时的 `auth.login`；16 = `checkNotify` 的 `device.info`；17/18 = `data.loopback(true/false)`；**id 19 = #4 第 1 次 `network.scan`**。
- `tx` 仅在写成功后记录，因此 tx 19 表示请求已写入 BLE，30s（`TIMEOUTS['network.scan']=30000`）内未收到匹配响应。
- 报告中文案「成因=链路已断（无断连事件，连接态滞后）」是客户端 `classifyScanTimeout()` 的归类：它在超时之后才取 `sA`，只比较随后 4s 内 `disconnects` 增量；若断连发生在 30s 等待期间，会被误写成「无断连事件」。此点属于小程序客户端问题，不能当作设备侧无断连的证据。
- 报告提示里的「固件看门狗又被订阅豁免挡住 / `rx_age_ms>90000`」已过时：741022d8d 所在代码的订阅态空闲回收为 `APP_BLE_IDLE_TERMINATE_SUBSCRIBED_S=300`（未订阅 90s），按双向静默触发；26s 自动重连窗口 < 300s，不能据此判定看门狗失效。

## 证据缺口（尚未闭环）

- 本机未发现 16:43 轮次的设备串口日志或小程序原始 BLE 报文日志文件；报告也明确说明只保留摘要、全文未导出。
- 报告未记录小程序版本/提交号。
- 因此**无法确认**：设备是否收到 `rx v1 cmd=network.scan id=19`；Wi-Fi 扫描是否启动/超时；是否发生 `central disconnected` 及 reason（如 0x208 / 0x222）；是否进入 `idle terminate`。

## 固件侧需要核查/补证的点

- `main/cmd.c:2820-2845` `network.scan` 分派（3s 节流、owner 冲突映射）。
- `main/wifi.c:4215-4244` 扫描命令链：`claim_auto` → `wait_connect_task_idle(15000)` → `scan_lock(20s)` → `perform_scan_impl`（内部最多等 `SCAN_DONE` 15s）。最坏排队耗时可能超过客户端 30s 超时，但本轮是否命中未知。
- 串口应关注：`main/ble_cmd.c:474-476` 的 `rx v1 cmd=network.scan id=19`；`main/wifi.c:4189` 的 `scan: not done in 15s — stopped (BLE coexistence starvation?)`；`main/bt_gatts_nimble.c:301-303` 的 `central disconnected (reason=0x..)`；`main/bt_gatts_nimble.c:547-549` 的 `idle terminate ...`。

## 建议下一步

1. **小程序侧**：修正 `classifyScanTimeout` 统计窗口（命令发送前记录断连计数/代次）；更新「订阅豁免」旧文案为 300s 双向静默语义。
2. **固件侧**：在另行设备授权下，用同一镜像/设备复现 #4，同步采集 UART0 串口与小程序原始 BLE 日志（记录客户端版本），按上述串口行判定是 BLE 写入/链路断开、Wi-Fi 扫描等待超 30s，还是设备未收到/未响应；未取得串口证据前不应改固件判定或宣称根因。

完整说明与脱敏报告见同一证据目录 `t4_c8e4_20261221/`（分支 `evidence/t4-c8e4-20261221`）。
