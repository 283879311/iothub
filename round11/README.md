# DP-07C 第十一轮整合回归证据包（脱敏）

- 日期：2026-12-20
- 设备：`IotHub-C8E4`
- 复用镜像：`1.3-c0c212ba-dirty` / `build_sha=9a7f2504c`（未重建、未重烧、未刷诊断镜像）
- 源整合 HEAD：`0ca91282`；产品源码：`da134461`；脚本归档基线：`7682fabb`
- 说明：本目录为第十一轮完整 A–F 回归的脱敏证据；不含凭据、token、设备 MAC、SSID、STA IP、网关、NVS 或固件镜像。原始载荷/分段/尾部字节保存在各阶段 `raw*/` 中；`data_b64`/哈希字段未改动，其余文本字段已脱敏。

## 结论：**第十一轮整合回归通过，第十轮首差未复现、根因未定。**

| 阶段 | 结果 | 摘要 |
|---|---|---|
| 准备/基线 | **PASS** | 身份镜像 `9a7f2504c`；路由 2/5/2；UART1 115200 8N1；TB 21883 在线；共享属性空；自定义 MQTT 无残留；TB 原凭据可恢复 |
| A 六向 4096 B | **PASS** | 18/18 轮通过，目标共 73728 B；R0/R1 固定 SHA 一致；每轮发送帧、目标原始分段/拼接/应用比较帧、未选端与尾部已保存；设备计数增量核对通过 |
| B CR-03 三端独立采时 | **PASS** | 3/3 轮；UART 128 B、BLE/MQTT 各 3328 B 精确；三端独立 callback/单读线程非空返回时间与带符号 delta_ns 保存（见 `stageB/rounds.jsonl`） |
| C 切换与断链 | **PASS** | F05 两种切换 3/3+3/3；F06 两种中断 3/3+3/3；CR-01 三种扇出 3/3+3/3+3/3；原始切换前/排空/切换后字节与串口设备事件保存 |
| D E01A/E01B 并发 | **PASS** | E01A 50/50、E01B 50/50；各 90000 B、10/10 管理查询；pipe 收发/`dp_enq_bytes` 各 30000、fail 0、overrun/drop/busy_timeout 0；管理查询最大延迟 E01A 864.71 ms / E01B 699.87 ms |
| E TB 远程改参 | **PASS** | TB RPC 三查询、96 B 实时属性、19200 改参重启、重复 19200 `effect=none` 不重启、恢复 115200 重启、两次回复先于重启、重启身份/保存/active/路由/TB/网络、双向 128 B @19200 与恢复后 @115200 全部通过 |
| F 600 s 观察 | **PASS** | 40 次 TB 遥测 / 10 次 BLE 状态；无重启/断链；最终独立回读镜像、在线、UART saved/active、路由、共享属性、网络基线 |
| F10 断电保持 | **NOT_COVERED** | 本轮未执行 |

## 过程与脚本问题说明（完整列表见 `result_summary.json`）
- Stage A：attempt1/2 在发送前因脚本 NameError 中止；attempt3 在一次 4096 B UART→BLE 发送后因脚本 TypeError 崩溃，主机原始帧未保存（串口/计数保留），未计轮次；有效 attempt4 完成 18/18。
- Stage B：设备计数键类型脚本缺陷，已用同一 pre/post 快照补充核对，设备未重跑。
- Stage C：F06 取消订阅初版判定把主机排队旧通知误判为设备续发；串口订阅事件与 notify 计数证明设备在 subscribe on 后仅发出新 128 B 标记；修正后 F06 重跑 6/6，原始记录与 raw 保留在 `stageC/attempts/`。
- Stage D：E01A 50/50 与统计完成后脚本镜像总结时因重复 event 关键字崩溃；E01A 轮次/统计证据有效，E01B 用修正脚本单独完成并通过。
- Stage E：attempt1/2 在配置写入前因串口 RPC 响应关联/截断日志 JSON 解析问题中止，保留原记录；有效运行通过。
- 独立线缆/GPIO 旁路抓包未提供；时间均为同一主机单调时钟、UART 单读线程非空返回、BLE `_on_data` 入口、MQTT `_on_message` 入口。主机回调顺序不证明设备锁状态。

## 目录
- `baseline/`：只读基线与端口探测
- `stageA/`：六向 4096 B 原始载荷/分段/控制/统计修正及脚本问题存档
- `stageB/`：CR-03 三端独立采时原始分段/字节/控制
- `stageC/`：F05/F06/CR-01 原始排空窗口字节、设备事件及修正记录
- `stageD/`：E01A/E01B 每轮三源/三目标原始分段、收尾、管理查询与统计
- `stageE/`：TB 查询、实时属性、改参/重启/回读与双向数据原始证据
- `stageF/`：600 s 遥测/BLE 状态检查、串口事件扫描与最终独立回读
- `serial/serial_events.txt`：连续串口日志中的关键事件摘录（脱敏）
- `firmware_r11_manifest.json`、`scripts_manifest.json`、`result_summary.json`、`SHA256SUMS`
