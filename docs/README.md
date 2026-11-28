# 固件 1.3 文档导航

产品能力与构建说明见[根 README](../README.md)。当前产品事实以源码和 `contract/v1/` 为准；本导航按文档职责分类，不把历史过程稿列为当前维护入口。

## 当前维护入口

- [固件 1.3 文档维护基线](baseline/固件1.3文档基线_2026-11-18.md)
- [BLE 当前架构与验收边界](architecture/BLE_架构与验收总览.md)
- [CMD 共享命令架构与权限边界](architecture/CMD共享命令架构与权限边界.md)
- [ThingsBoard MQTT 架构与验收总览](architecture/MQTT_架构与验收总览.md)
- [Wi-Fi / Operation owner fencing](architecture/WIFI-OP-RESOURCE-RACE_主文档.md)
- [OTA 与启动回滚边界](architecture/OTA_架构与验收总览.md)
- [BLE v1 命令协议](protocol/BLE命令协议规范.md)
- [BLE 微信小程序交互参考](protocol/BLE微信小程序交互协议_T4_2026-10-24.md)

## 状态台账

- [CMD 唯一任务台账](status/CMD任务台账.md)
- [S6 现场验收状态与操作边界](status/S6现场验收总览.md)

## 设计与审查依据

- [CMD-04 快照方案总纲](design/CMD/CMD-04_status快照方案_2026-11-14.md)
- [CMD-04a operation_status 设计](design/CMD/CMD-04a_operation_status快照清单与判定表_2026-11-14.md)
- [CMD-04b network_status 设计](design/CMD/CMD-04b_network_status快照清单与判定表_2026-11-14.md)
- [CMD-02/03 并发静态审查（历史基线）](reviews/CMD/CMD-02_03_并发静态审查_2026-11-15.md)
- [CMD-04c 已实施部分审查证据](reviews/CMD/CMD-04c_execute_method内联快照清单与判定表_2026-11-14.md)
- [CMD-05 config/profile 锁序审查](reviews/CMD/CMD-05_config_profile锁序审查_2026-11-15.md)
- [P0/P1 阶段性基线与客户端审查输入（2026-11-24）](reviews/CMD/P0-P1阶段性基线_2026-11-24.md)：P0 审核依据（正式处置见 CMD 台账 §2.1）、H1-P1 设备覆盖分层与 cleanup 时序输入。
- [CMD-03 WAIT200 与 NVS 验收规范（2026-11-25）](reviews/CMD/CMD-03_WAIT200与NVS验收规范_2026-11-25.md)：WAIT200 全调用 250 ms 上限、cleanup 1 s 观察窗口与 NVS 系统管理数据例外口径；§4 含阶段 B 关闭记录（限 WAIT200，不关闭 CMD-03/P0）。
- [C15-2 BUSY 剩余覆盖设计（2026-11-26）](design/CMD/C15-2_BUSY剩余覆盖设计_2026-11-26.md)：begin expire-hook 方案前置条件；trial/终态 job_op 当前 NOT_COVERED；原始 BUSY 未解释、BLE 大响应观察。
- [C15-2 expire hook 与 defer 诊断设计（2026-11-27）](design/CMD/C15-2_expire_hook与defer诊断设计_2026-11-27.md)：test-only hook 目标过滤/同步、MQTT defer per-call 诊断、锁序、Host 矩阵与编译隔离候选。
- [C15-2 Telemetry REST + Attributes + BLE 混合观测判据与 harness 设计（2026-11-28）](design/CMD/C15-2_TelemetryREST混合观测判据与harness设计_2026-11-28.md)：字段唯一来源、样本-操作时间关联、observer/device/operation 三类失败分离、Host 矩阵；设备验证未授权。
- [C15-2 Telemetry REST 混合观测 Host 验收（2026-11-28）](reviews/CMD/C15-2_TelemetryREST_Host验收_2026-11-28.md)：rev3 108 项 Host PASS；写前样本排除（实际 `tx_time` 下界）、每键基线新鲜度、REST/BLE 身份绑定、`main/`/`contract/` 零变更、无 MQTT/token 依赖；设备阶段未启动。
- [C15-2 preflight-only 零写路径 Host 验收（2026-11-28）](reviews/CMD/C15-2_PreflightOnly_Host验收_2026-11-28.md)：rev4 118 项 Host PASS；`--preflight-only` 结构上零写、UUID 404/名称错配分支、0 写断言；阶段 B 仍未授权。
- [C15-2 REST precheck 与 cadence 门禁 Host 验收（2026-11-28）](reviews/CMD/C15-2_RESTPrecheck_Host验收_2026-11-28.md)：rev5 142 项 Host PASS；15 min 只读连续性/offset、authority+tenant 403、cadence 门禁、P7a/P7b 映射；设备阶段未启动。
- [C15-2 P12 query_wall 修正 Host 验收（2026-11-28）](reviews/CMD/C15-2_P12QueryWall_Host验收_2026-11-28.md)：rev6 145 项 Host PASS；`query_wall` 紧贴 timeseries 调用、同值计算窗口/offset、客户端边界过滤；设备阶段未启动。
- [C15-2 G0 测试版短时预检（2026-11-28）](reviews/CMD/C15-2_G0短时预检_2026-11-28.md)：§9.1 放行后 24 s G0_PASS；BLE/REST 只读、身份与 120 s 连续性；非正式版/P11/P12 授权。
- [C15-2 阶段 B 正式执行记录（2026-11-28）](reviews/CMD/C15-2_阶段B正式执行记录_2026-11-28.md)：P11/P12 PASS；B0 `FAIL/status_inconsistent`（wire `mode` vs harness `net_mode`）后 STOP；B1–B4 未执行。
- [C15-2 network.status Contract/固件字段不一致记录（2026-11-28）](reviews/CMD/C15-2_network_status字段不一致记录_2026-11-28.md)：正式字段 `net_mode`；固件 `mode` 为实现偏差；Contract/Host 不修改，B0 保持 FAIL，阶段 B STOP。
- [C15-2 network.status 字段修复评估（2026-11-28）](reviews/CMD/C15-2_network_status字段修复评估_2026-11-28.md)：Contract 自身对同一 builder 声明不一致；T4 文档/工具用 `mode`、C15-2 用 `net_mode`；列出 A–D 修复选项与协议决策前置。
- [C15-2 小程序 network.status 消费者核查（2026-11-28）](reviews/CMD/C15-2_小程序network_status消费者核查_2026-11-28.md)：只读核查 `aa4a9cf`/`bba65b5`/`5ffe17b`；仅 `acceptance.js:917` 读 `mode`；无 `network.status.net_mode` 消费者；版本分布 UNKNOWN。
- [C15-2 network.status 字段统一设计（单字段 `net_mode`，2026-11-29）](design/CMD/C15-2_network_status字段迁移设计_2026-11-29.md)：C 双字段方案已撤回；`net_mode` 正式、`mode` 为错误字段并统一修正；Contract/固件/Host/客户端同步；DRAFT/PENDING。
- [C15-2 network.status 字段统一设计评审（2026-11-29）](reviews/CMD/C15-2_network_status字段统一设计评审_2026-11-29.md)：R1–R6 全部 PASS，正式设计评审 **PASS（仅设计，不含实施授权）**；O1–O3 遗留项；主仓/客户端/设备授权均未授予。
- [C15-2 net_mode 主仓实施构建环境阻断记录（2026-11-29）](reviews/CMD/C15-2_net_mode实施构建环境阻断记录_2026-11-29.md)：方案 A 后生产 build-only **PASS**（`1.3-8ccef54`，镜像 1,182,480 B）；wire 仍 **NOT_COVERED**；早期两次环境门禁失败保留为历史。
- [固件长期运行与异常韧性测试计划（2026-11-29）](design/固件长期运行与异常韧性测试计划_2026-11-29.md)：SOAK-01～06 门禁、停止条件与状态定义；**DRAFT / NOT_AUTHORIZED**；全部 `BLOCKED`，未授权执行；新固件 `build_sha` 待设备核验。
- [C15-2 MQTT 路径判据与 harness 设计（2026-11-28，HISTORICAL）](design/CMD/C15-2_MQTT路径判据与harness设计_2026-11-28.md)：被上一份设计取代；保留 attributes 字段来源冲突与第二 MQTT 会话副作用记录。
- [C15-2 hook/defer 诊断实现与 Host 验证（2026-11-27）](reviews/CMD/C15-2_hook_defer诊断实现与Host验证_2026-11-27.md)：实施基线、H1–H27 结果、构建/符号隔离与 NOT_COVERED 清单。
- [C15-2 hook 路径设备验证（2026-11-28）](reviews/CMD/C15-2_hook路径设备验证_2026-11-28.md)：A0 连接参数预检 + A1 真 300 s TTL 的 hook 路径结果；C15-2 原始 NOT_COVERED 与 CMD-15 `TEST_PENDING` 不变。
- [P2 启动定义（2026-11-28）](reviews/P2/P2启动定义_2026-11-28.md)：候选 A 连接参数条目生命周期验证；重置分类（power off/on 保留 vs 驱动释放清除）、五条判据与停止条件；未启动、不授权设备操作。
- [MQTT 运行态与 config 同步实施证据](reviews/MQTT/MQTT运行态与config同步复核_2026-11-15.md)

设计文件说明设计约束，审查文件保存限定时点的证据；任务状态只在对应台账维护，专项材料不另行维护状态。

## 操作授权

- [S6 阶段 B 一次性操作授权申请](authorization/S6阶段B操作授权申请_2026-11-16.md)：当前为待批准申请，不是操作授权。未取得明确批准前不得进行设备操作。
- [C15-2 阶段 B 设备验证计划与预检清单（2026-11-28）](authorization/C15-2_阶段B设备验证计划与预检清单_2026-11-28.md)：PENDING；B0–B4/B6 零写、B5 单次写；执行 commit/镜像 SHA 以授权文档为准，rev6 `0d790b3` 仅 Host 执行器基线；**不是授权**，未启动设备操作。
- [C15-2 阶段 B 设备操作授权申请（草案，2026-11-28）](authorization/C15-2_阶段B设备操作授权申请_2026-11-28.md)：DRAFT/PENDING；动态窗口（测试版 G0 ≤10 min、正式版 ≤4 h，两次独立放行）；checkout `4e362b8`、工具基线 `0d790b3`/`55ebae9`、ota_0 读回 `fe630074…`；§4.2 测试环境 REST 风险确认已记录；§6.1 B5+B6 联合包已定义但 B5/B6 均未批准；未签署，**不是授权**。

## 设备报告与原始证据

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
