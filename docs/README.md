# 固件 1.3 文档导航

产品能力与构建说明见[根 README](../README.md)。当前产品事实以源码和 `contract/v1/` 为准；本导航按文档职责分类，不把历史过程稿列为当前维护入口。

## 当前维护入口

- [M1-12 MQTT 配置版本与条件保存](protocol/M1-12.md)
- [WIFI-02 小程序配网、主备网络与服务状态](protocol/WIFI-02.md)
- [固件 1.3 文档维护基线](baseline/固件1.3文档基线_2026-11-18.md)
- [BLE 当前架构与验收边界](architecture/BLE_架构与验收总览.md)
- [CMD 共享命令架构与权限边界](architecture/CMD共享命令架构与权限边界.md)
- [ThingsBoard MQTT 架构与验收总览](architecture/MQTT_架构与验收总览.md)
- [Wi-Fi / Operation owner fencing](architecture/WIFI-OP-RESOURCE-RACE_主文档.md)
- [OTA 与启动回滚边界](architecture/OTA_架构与验收总览.md)
- [BLE v1 命令协议](protocol/BLE命令协议规范.md)（含 M1-11 蓝牙固定 Token 绑定）
- [BLE 微信小程序交互参考](protocol/BLE微信小程序交互协议_T4_2026-10-24.md)

## 状态台账

- [CMD 唯一任务台账](status/CMD任务台账.md)
- [S6 现场验收状态与操作边界](status/S6现场验收总览.md)
- [MQTT-EVENT-GUARD 稳定性改进](status/MQTT-EVENT-GUARD.md)

- [OTA-07 · 1.3.4 单设备升级与遥测验收](reports/OTA-07_1.3.4_2026-12-31.md)（HISTORICAL）。三轮正常升级和四份镜像摘要。

## 设计与审查依据

- [MCU-01 · UART2 外部单片机指令接口](protocol/MCU-01_UART2.md)（CURRENT）。指令、接线、帧校验、STC 应答示例与 OTA-07 验证。

- [UART1、BLE、MQTT 三路数据转发与推进计划](design/data-pipe-plan-20261219.md)（PENDING，2026-12-20）。涵盖 MQTT 分片、分源队列、串口发送、路由查询、三路联调、DP-06B 长连接验收、DP-07 ThingsBoard 双向 RPC、DP-07A 接收边界与短读合并、DP-07B MQTT 发送隔离及低速串口。进度见 [CMD 台账](status/CMD任务台账.md) 中的 DP 专项。
- [DP-07C 整合回归任务书](design/DP-07C-handoff.md)（HISTORICAL，2026-12-20）。第十轮首失败、两次诊断及第十一轮完整回归的执行条件和判据。
- [R-03 BLE 实际断链积压验证方案](design/R-03_BLE断链积压验证方案_2026-12-21.md)（PENDING，2026-12-21）。MQTT→BLE 与 MQTT→BLE+UART1 两种断链积压场景、真实积压判据、3 轮连续验证及 NOT_COVERED 口径；仅测试方案，未授权设备操作。
- [代码模块重构建议（2026-12-13）](design/代码模块重构建议_2026-12-13.md)：基于 `main@c3f53713` 的只读静态审查；列出 Wi-Fi/CMD 优先拆分建议、MQTT 后续评估项及暂不重构模块，不构成代码实施授权。
- [CMD-04 快照方案总纲](design/CMD/CMD-04_status快照方案_2026-11-14.md)
- [CMD-04a operation_status 设计](design/CMD/CMD-04a_operation_status快照清单与判定表_2026-11-14.md)
- [CMD-04b network_status 设计](design/CMD/CMD-04b_network_status快照清单与判定表_2026-11-14.md)
- [CMD-02/03 并发静态审查（历史基线）](reviews/CMD/CMD-02_03_并发静态审查_2026-11-15.md)
- [CMD-04c 已实施部分审查证据](reviews/CMD/CMD-04c_execute_method内联快照清单与判定表_2026-11-14.md)
- [CMD-05 config/profile 锁序审查](reviews/CMD/CMD-05_config_profile锁序审查_2026-11-15.md)
- [P0/P1 阶段性基线与客户端审查输入（2026-11-24）](reviews/CMD/P0-P1阶段性基线_2026-11-24.md)：P0 审核依据（正式处置见 CMD 台账 §2.1）、H1-P1 设备覆盖分层与 cleanup 时序输入。
- [CMD-03 WAIT200 与 NVS 验收规范（2026-11-25）](reviews/CMD/CMD-03_WAIT200与NVS验收规范_2026-11-25.md)：WAIT200 全调用 250 ms 上限、cleanup 1 s 观察窗口与 NVS 系统管理数据例外口径；§4 含阶段 B 关闭记录（限 WAIT200，不关闭 CMD-03/P0）。
- [CMD-03-R1 独立代码复核（2026-12-07）](reviews/CMD/CMD-03-R1_独立代码复核_2026-12-07.md)：stale finish 收敛、终态/清理/并发复核；Host、TSan、50 次重复和构建证据；设备验证不作为功能完成条件。
- [C15-2 BUSY 剩余覆盖设计（2026-11-26）](design/CMD/C15-2_BUSY剩余覆盖设计_2026-11-26.md)：begin expire-hook 方案前置条件；trial/终态 job_op 当前 NOT_COVERED；原始 BUSY 未解释、BLE 大响应观察。
- [C15-2 expire hook 与 defer 诊断设计（2026-11-27）](design/CMD/C15-2_expire_hook与defer诊断设计_2026-11-27.md)：test-only hook 目标过滤/同步、MQTT defer per-call 诊断、锁序、Host 矩阵与编译隔离候选。
- [C15-2 poke-only restart 取消设计（2026-12-13）](design/CMD/C15-2_poke_restart取消设计_2026-12-13.md)：restart 意图分级（POKE/ENSURE/FORCED）、poke latch、commit 点过时判定、defer pending 交接；含 Host 模型、生产实现、ESP-IDF 构建与 POKE 指定设备路径验证；FORCED/defer 设备路径仍 `NOT_COVERED`。
- [C15-2 poke-only restart 取消设备验证（2026-12-13）](reviews/CMD/C15-2_poke_restart取消设备验证_2026-12-13.md)：镜像 `1.3-a80193a1`；poke 后 MQTT 自连，排队 poke 通知 skip、无额外重建/断连；恢复原始固件与 302 配置。
- [C15-2 hook/defer 诊断实现与 Host 验证（2026-11-27）](reviews/CMD/C15-2_hook_defer诊断实现与Host验证_2026-11-27.md)：实施基线、H1–H27 结果、构建/符号隔离与 NOT_COVERED 清单。
- [C15-2 hook 路径设备验证（2026-11-28）](reviews/CMD/C15-2_hook路径设备验证_2026-11-28.md)：A0 连接参数预检 + A1 真 300 s TTL 的 hook 路径结果；C15-2 原始 NOT_COVERED 与 CMD-15 `TEST_PENDING` 不变。
- [C15-2 BUSY 诊断设备执行（2026-12-13）](reviews/CMD/C15-2_BUSY诊断设备执行_2026-12-13.md)：65D8 单次 tryconnect 受理（非 busy）→ `failed/wrong_password` 16.1 s、stages 快照、STA 49.5 s / MQTT 56.3 s 恢复；`C15_BUSY_DIAG` 0 行（NOT_REPRODUCED）；C15-2 整体 PARTIAL、CMD-15 `TEST_PENDING`。
- [C15-2 netcheck poke restart 观察（2026-12-13）](reviews/CMD/C15-2_netcheck_poke_restart观察_2026-12-13.md)：MQTT 连上后仍执行一次已排队 restart（约 1.1 s 多余断连）；仅观察，不归因 PR #7、不改代码。
- [P2 启动定义（2026-11-28）](reviews/P2/P2启动定义_2026-11-28.md)：候选 A 连接参数条目生命周期验证；重置分类（power off/on 保留 vs 驱动释放清除）、五条判据与停止条件；未启动、不授权设备操作。
- [T5 V2 VBUS 硬复位与广播恢复观察方案（2026-12-13）](design/BLE/T5_V2_VBUS硬复位与广播恢复观察方案_2026-12-13.md)：VBUS 断电/上电测试矩阵、断连直接重广播与 WDT 观察项；广播 watchdog 静默故障保持 NOT_COVERED；G2 技术审查通过（rev3）；2026-12-13 记为 DEFERRED（硬件前置与收益评估），G3 未授权/未执行。
- [ThingsBoard MQTT OTA](design/OTA/ThingsBoard_MQTT_OTA_2026-12-30.md)（CURRENT）。后台分配、MQTT 分块接收、版本上报、目标识别、整包 SHA-256、备用槽写入、启动选择、跨重启确认、失败包抑制、C8E4 实测与 1.3.3 进度遥测。
- [OTA 立项草案](design/OTA/OTA_立项与阶段划分_2026-12-13.md)（HISTORICAL）。原传输建议已被 MQTT 方案取代。
- [MQTT 运行态与 config 同步实施证据](reviews/MQTT/MQTT运行态与config同步复核_2026-11-15.md)

设计文件说明设计约束，审查文件保存限定时点的证据；任务状态只在对应台账维护，专项材料不另行维护状态。

## 操作授权

- [S6 阶段 B 一次性操作授权申请](authorization/S6阶段B操作授权申请_2026-11-16.md)：当前为待批准申请，不是操作授权。未取得明确批准前不得进行设备操作。

## 设备报告与原始证据

- [M1-12 1.3.7 → 1.3.8 OTA 与 MQTT 配置冲突验收（2027-01-01）](reports/M1-12_1.3.8_2027-01-01.md)：ThingsBoard OTA、两编辑者 BLE 条件写冲突、恢复与平台重连/绑定、重启持久化、MQTT RPC 写保护通过；原始证据仅本地保留。
- [STAB-01 · Wi-Fi/MQTT 在线稳定性观察（2027-01-02）](reviews/STAB-01_Wi-Fi_MQTT在线稳定性观察_2027-01-02.md)：单独记录 1.3.8 升级前离线、打开串口触发上电复位后恢复的事实；24 小时 ThingsBoard 只读被动观察进行中，根因未确定，未修改生产源码。
- [HW-BLE-01 主动断链及广播恢复稳定性验收（2026-12-22）](reports/HW-BLE-01_主动断链及广播恢复稳定性验收_2026-12-22.md)：C8E4 / 固件 `1.3-24485527-dirty`（`741022d8d`）；30/30 轮主动断开→独立扫描→重连→登录→`device.status` 通过，reason `0x213` 一致，广播重启/订阅释放与恢复完整，无故障、无适配器重启；统计摘要见 [evidence](evidence/HW-BLE-01_2026-12-22/README.md)，原始日志仅本地保留。
- [R-03 BLE 实际断链积压验证](reports/R-03_BLE实际断链积压验证_2026-12-21.md)（2026-12-21）。C8E4 / `main@76a55005` / 复用 `741022d8d`：S1/S2 各连续 3 轮通过，真实积压、重连零旧续发、新 128 B 双端精确及 S2 UART1 旧 4096 B 完整；含第 1–4 次尝试与恢复记录。
- [R-01 UART 运行态统计真机验收](reports/R-01_UART运行态统计验收_2026-12-21.md)（2026-12-21）。C8E4 / `main@24485527` 补丁构建 `741022d8d` 的 Host、构建与 A–G 真机验收通过；含计数语义、并发快照及四次脚本尝试记录。
- [主线正式候选 RC 真机冒烟验收](reports/RC_16fe94a7_真机冒烟验收_2026-12-20.md)（2026-12-20）。C8E4 / `1cb358125` 干净构建、Host 回归和 A–E 冒烟通过。含启动采样范围、计数更正、并发重跑及恢复记录。
- [DP-05 三通道数据网关真机功能验收报告（十一轮）](reports/DP05_三通道数据网关真机功能验收报告_2026-12-19.md)。第 21 节记录同一镜像 A–F 通过、CR-03 三端采时及原始尝试。第 20 节保留 UART1→BLE 的等长内容差异和两次诊断，根因未定。第 19 节记录四档串口及 Host 阻塞注入。F10 断电保持尚未覆盖。
- [S6 阶段 A owner 回归结果](reports/S6阶段A回归结果_R1R2R3R5_2026-11-15.md)
- [S6 阶段 A 烧录事故记录](reports/S6烧录事故记录_2026-11-15.md)
- [CMD-02/15 联合验证执行记录](reports/CMD-02_15_执行记录_2026-11-16.md)：阶段 1/2 执行事实；阶段 3 见 2026-11-26 报告。
- [CMD-02/15 阶段 3 设备回归结果（2026-11-26）](reports/CMD-02_15_阶段3设备回归结果_2026-11-26.md)：CMD-02 阶段 3 PASS；CMD-15 C15-1 PASS、C15-2 NOT_COVERED；P0 按路径 A 关闭。
- [S6 阶段 A 分区证据](evidence/S6_stageA/README.md)
- [S6 阶段 B 镜像 manifest](evidence/S6_stageB/images_manifest.md)
- [S6 阶段 B 身份采集](evidence/S6_stageB/identity_2026-11-15/README.md)
- [CMD-03 Phase A clean-cycle 设备与 NVS 核验（2026-11-25）](evidence/CMD-03_phase_a_clean_2026-11-25/README.md)：clean-tree T13/T19 PASS、WAIT200 pilot、NVS 前后一致、生产 main 恢复。
- [CMD-03 Phase B WAIT200 重复测量（2026-11-25）](evidence/CMD-03_phase_b_wait200_2026-11-25/README.md)：空闲与 BLE 负载两臂各 10/10 PASS；NVS 整分区 SHA 不一致仍保留 FAIL，`phy/cal_data` 按 D1 作为系统管理数据例外记录；阶段 B 已按定义 A 关闭（仅限 WAIT200 测量与验收决策）。
- [H1-P1 main 固件设备验收（2026-11-24）](evidence/H1-P1_device_main_2026-11-24/README.md)：设备 `IotHub-65D8`；构建/设备证据执行于 `0e4d49c`，证据文档合入 `956afcd`；设备侧 200 ms 与设备侧完整并发矩阵为 NOT_COVERED。
- [CMD-02/15 阶段 3 证据（2026-11-26）](evidence/CMD-02_15_stage3_2026-11-26/README.md)：r1–r7 原始结果、harness 缺陷与恢复核验。

## 历史材料

- [R-NET 设备验收报告](archive/2026-11/R-NET设备验收报告_2026-11-07.md)：原设备、原镜像和原测试范围的历史证据。
- [T5 首轮 50 轮 soak](archive/2026-10/T5_2026-10-24_50轮_mixed_serial.md)：仅供追溯，不代表当前固件验收。
- [BLE T5 常态化韧性计划](archive/2026-10/BLE常态化韧性验收_T5_2026-10-24.md)：历史方案，不是当前执行计划或设备授权。
- `archive/` 保存已退出当前维护集但仍有追溯价值的材料；不因归档而改变原始证据。

## 仓库级测试与工具

- [主机测试入口](../tests/README.md)
- [BLE P0 harness 与结果索引](../tools/ble_p0/README.md)
- [BLE P0 历史过程材料索引](../tools/ble_p0/results/README.md)
- 协议契约：`../contract/v1/`

## 文档状态约定

文档状态字段统一使用以下值：

- `CURRENT`：当前维护的权威说明或状态台账。
- `PENDING`：尚待实施、评审或授权的设计/申请材料。
- `HISTORICAL`：历史方案、审查、验收或事故证据；不代表当前功能状态。
- `RETIRED`：已被替代或明确不再使用的材料。

`ACTIVE` 统一改为 `CURRENT`；`ARCHIVED` 是存储位置，不是文档状态；`FROZEN` 的历史快照以 `HISTORICAL` 标识并保留不可变性说明；`CODE_DONE` 属于任务实施状态，不作为文档生命周期状态。任务台账中的 TODO、IN_PROGRESS、TEST_PENDING、PASS、DEFERRED 等仍按各自任务语义解释，不与文档状态混用。


## 仓库级协作规则

- [AGENTS.md](../AGENTS.md)：仓库级 Agent/协作者规则，涵盖授权边界、产品与架构约定、协议、设备安全、测试证据和文档维护。
