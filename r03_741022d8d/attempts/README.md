# R-03 尝试记录

- attempt1：使用 Bleak/BlueZ `Device1.Disconnect()`；断开调用约 2.5 s，旧 4096 B 已全部提交（`tx=4096, drop=0`，旧连接收到 4096 B）。判 `NOT_COVERED`，非设备失败。
- attempt2：使用 `bluetoothctl power off` 触发物理断链；因命令/链路拆除延迟，旧 4096 B 仍全部提交（`tx=4096, drop=0`，主机前缀 2045 B）。判 `NOT_COVERED`。
- attempt3：使用 BlueZ D-Bus `Adapter1.Powered=false` 物理断链，已建立真实积压（串口 diag：`pipe[1]` tx 增量 1277 B、drop 增量 2819 B，合计 4096；`pipe[2].rx` +4096）。但回连后旧 Bleak D-Bus 客户端未关闭，BlueZ 保留重复 StartNotify 注册，CMD 响应重复交付导致命令解析超时；该轮未形成有效记录，已归档控制/stdout 并在后续关闭旧客户端后恢复。
- attempt4：脚本 `save_uart_jsonl()` 调用参数错误，轮次在保存证据前中止；已归档控制/stdout 并修复后重跑。设备已恢复。
- attempt5：正式 3+3 轮全部 PASS（主 `rounds/` 目录），设备恢复基线核验通过。
