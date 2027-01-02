# CMD 当前任务台账（固件 1.3）

> 文档状态：CURRENT。源码核对基线见 [固件 1.3 文档维护基线](../baseline/固件1.3文档基线_2026-11-18.md)；任务台账只保留证据提交/短 SHA，不维护全局源码基线 SHA。
>
> 本文只维护 CMD 当前任务状态、未完成事项、关键实现约束和必要验证证据。历史交接、申请修订过程和重复审查叙述不在此累计。当前命令行为以源码及 `contract/v1/` 为准；Contract 仍为 `1.1-draft`。
> **状态唯一性：** 本文是 CMD 任务状态、优先级和关闭条件的唯一维护入口。CMD-02/03、CMD-04 系列、CMD-05 等专项文件只保存其对应的设计/审查/验证证据，不得另行维护当前任务状态；如与本文状态描述冲突，以本文为准。

## 1. 当前任务状态

状态含义：`TODO` 未开始；`REVIEWED` 静态审查完成；`IN_PROGRESS` 有未关闭的实施/验证工作；`IMPLEMENTED` 功能实现完成且 Host/构建证据齐备，独立审查或功能关闭未完成；`TEST_PENDING` 代码已改但指定验证未完成；`PASS` 必须有对应代码、测试和验收证据；`DEFERRED` 经明确决策暂缓。

| ID | 优先级 | 当前事项 | 状态 | 当前结论 / 关闭条件 |
|---|---|---|---|---|
| MCU-01 | P1 | [UART2 指令](../protocol/MCU-01_UART2.md) | DEFERRED | 1.3.4 已保留通用指令，Host 通过。外接芯片未实测，暂停后续芯片适配、规则链与小程序调整。 |
| OTA-08 | P1 | [首次目标查询重试](../design/OTA/ThingsBoard_MQTT_OTA_2026-12-30.md) | TEST_PENDING | 1.3.5 独立候选。仅普通首次快照超时后最多补查两次，待真机验证。断网、掉电、回滚、同包抑制与换包另列验收。 |
| OTA-07 | P1 | [1.3.3 → 1.3.4](../reports/OTA-07_1.3.4_2026-12-31.md) | PASS | 2026-12-31。单机正常升级，ota_1 valid，UPDATED，build_sha 325b0adda，配置保持。 |
| OTA-06 | P1 | [下载进度与日志](../reports/OTA-07_1.3.4_2026-12-31.md) | PASS | 1.3.3 作为接收端，0–100 每 5% 一档，最终 1203584 B，233 s，41167 bit/s。 |
| OTA-05 | P0 | [单设备实测](../design/OTA/ThingsBoard_MQTT_OTA_2026-12-30.md) | IN_PROGRESS | 2026-12-30。执行方报告 C8E4 正常升级 1.3.1 → 1.3.2 通过，ota_1 valid，UPDATED。后台 API 分配。页面操作、异常断电断网与失败回滚未覆盖。 |
| OTA-04 | P0 | [重启确认、回滚及终态](../design/OTA/ThingsBoard_MQTT_OTA_2026-12-30.md) | TEST_PENDING | 2026-12-30。Host 12/12 和 ESP-IDF 离线双构建通过。安装版增加持久化事务、当前会话与服务检查、平台终态和失败包抑制。默认关闭安装。正常升级见 OTA-05，异常回滚待实机验证。 |
| OTA-03 | P0 | [备用槽写入与启动切换](../design/OTA/ThingsBoard_MQTT_OTA_2026-12-30.md) | TEST_PENDING | 2026-12-30。Host 12/12 及 ESP-IDF 默认和安装两版通过。安装版含首块校验、顺序写入、Flash 回读、重新查询分配及选槽。默认 APP_TB_OTA_INSTALL=OFF。单设备正常切槽见 OTA-05，异常中断待实测。 |
| OTA-02 | P0 | [MQTT 分块接收与整包校验](../design/OTA/ThingsBoard_MQTT_OTA_2026-12-30.md) | TEST_PENDING | 2026-12-30。Host 10/10 通过，三种 gateway 配置通过。ESP-IDF 离线构建及镜像核验通过。仅流式接收与 SHA-256 校验，不写 Flash。安装版正常下载见 OTA-05，默认只校验版尚未实测。 |
| OTA-01 | P0 | [ThingsBoard MQTT 版本与目标识别](../design/OTA/ThingsBoard_MQTT_OTA_2026-12-30.md) | TEST_PENDING | 2026-12-30。仅后台分配，设备仅使用 MQTT。Host 回归 10/10 通过，ESP-IDF 离线构建及镜像校验通过。单台正常分配与配置保持见 OTA-05，重连与撤销待实测。下载进度见 OTA-06。 |
| M1-12 | P0 | [MQTT 配置版本与条件保存](../protocol/M1-12.md) | PASS | 2027-01-01。1.3.7→1.3.8 ThingsBoard OTA、两编辑者 BLE 条件写冲突、非法条件拒绝、恢复后平台重连/绑定、重启持久化、MQTT RPC 写权限限制真机验收通过（[验收报告](../reports/M1-12_1.3.8_2027-01-01.md)，build_sha 5aee7e573）。Host/Contract 27 项与构建通过。小程序适配待实施；未覆盖出厂恢复/回退、Flash 断电注入、OTA 回滚。 |
| STAB-01 | P1 | [Wi-Fi/MQTT 在线稳定性观察](../reviews/STAB-01_Wi-Fi_MQTT在线稳定性观察_2027-01-02.md) | IN_PROGRESS | 2027-01-01 1.3.8 升级前离线事件单列观察，根因未定，不修改生产源码。2027-01-02 起每 60 秒只读 ThingsBoard 已有数据、持续 24 小时（不发送 RPC/不连接 BLE/不打开串口）；正常心跳约 10 秒，>30 秒未更新记异常，连续 5 分钟未更新标记疑似离线。与 M1-12 验收分开，不阻塞功能归档。 |
| WIFI-02 | P0 | [BLE 仅验证 Wi-Fi 与主备状态](../protocol/WIFI-02.md) | HOST_PASS / BUILD_PASS / DEVICE_PENDING | 基于 1.3.6。待实板确认仅局域网提交与重启持久化、BLE 在线主备切换、服务恢复、断开快照与平台重连属性。 |
| WIFI-PROFILE-01 | P0 | [BLE 板内凭据试连](../protocol/BLE命令协议规范.md) | TEST_PENDING | 能力位及板内试连与原 operation 共用。待真机核验切换、开放网络、取消与断链恢复、重新上电和实际状态回读。 |
| M1-05 | P0 | [BLE 测试授权](../protocol/BLE命令协议规范.md) | TEST_PENDING | 2026-12-27。仅测试构建提供 cloud.bind，独立 RAM 授权，密码变更后重新登录。Host 双模式与小程序离线核对通过。ESP-IDF、平台、手机待验证。 |
| M1-04B | P0 | [物联随控 BLE 云端绑定](../protocol/BLE命令协议规范.md) | TEST_PENDING | 共享属性查询、离线缓存和 cloud 显式回读。2026-12-27 隔离候选 Host 与 Contract 5 项通过。待 ESP-IDF 构建与独立授权的实平台及手机端验收。小程序模拟通过不代表固件通过。 |
| CMD-01 | P0 | `io.get` Wi-Fi runtime 读取快照 | PASS | 修复 `add93e7`；构建通过；BLE/MQTT `io.get` 与 `network.status` 一致性对读通过（[复测记录](../reviews/WIFI-OP-RESOURCE-RACE_CMD-01_设备复测记录_2026-11-22.md)，设备 65D8 / `1.3-1ff92db`） |
| CMD-02 | P0 | `s_net_async` 字段所有权与读点 | PASS | 七处读点已实施（`28f9090`）；阶段 1 ESP-IDF fullclean/build 和阶段 2 host tests 按执行报告通过；阶段 3 于 2026-11-26 执行 r1–r7：C2-1、C2-2、C2-3 absent、C2-4 每轮 PASS，C2-3 `got_ip` NOT_COVERED（整体 PARTIAL，按授权接受），判定 PASS（[报告](../reports/CMD-02_15_阶段3设备回归结果_2026-11-26.md)，[证据](../evidence/CMD-02_15_stage3_2026-11-26/README.md)） |
| CMD-03 | P0 | operation 锁序、回调时序及 expiring 窄窗口 | PASS | H1-P1 已进入 `main`：本轮执行基线 `0e4d49c`（PR #4 merge；全局源码维护基线见 `docs/baseline/`），证据文档 `956afcd`。Host `tests/cmd_net_job` 为 24 个可执行用例（T09 拆为 T09a/T09b）：23 PASS + T09a EXPECTED、0 failed；`tests/operation_host` S1–S5 各 50/50；断言 A1/A2/A3/A4/A5/A5h/A7 均 PASS（无独立 A6 断言）；ESP-IDF build 证据来自 `0e4d49c`（PASS），`956afcd` 仅证据文档合并。设备 65D8 / `1.3-0e4d49c` / `build_sha=659cf7f1c` 的外部可触发 cancel、重复 cancel、BLE 断连 cleanup、持久恢复、网络/MQTT 恢复 PASS（[证据](../evidence/H1-P1_device_main_2026-11-24/README.md)）。阶段 A v2 clean-cycle（测试专用 helper 分支 `407be43`，未合入 `main`）设备侧 T13/T19 PASS，NVS 前后一致，生产 `main` `956afcd` 已恢复并核验（[证据](../evidence/CMD-03_phase_a_clean_2026-11-25/README.md)）。阶段 B WAIT200 于 2026-11-25 完成：空闲 10/10 + BLE 负载 10/10 PASS，全调用墙钟 200–210 ms，`T_max=250 ms` 已冻结；NVS 整分区不一致（仅 `phy/cal_data`），按 D1 记为系统管理数据例外，持久配置一致（[证据](../evidence/CMD-03_phase_b_wait200_2026-11-25/README.md)，[验收规范](../reviews/CMD/CMD-03_WAIT200与NVS验收规范_2026-11-25.md)）。阶段 B 已按定义 A 关闭（限 WAIT200 测量与验收决策，见[规范 §4](../reviews/CMD/CMD-03_WAIT200与NVS验收规范_2026-11-25.md)）。CMD-03 已按路径 A 关闭为 `PASS`（2026-11-25 独立评审，依据上述 Host/设备证据与路径 A 设备适用性口径）。设备侧 T01–T12、T14–T18、T20–T23 按路径 A 以 Host 证据验收，不纳入设备补测（设备侧 NOT_COVERED）。 |
| CMD-03-R1 | P0 | stale operation finish 收敛与终态保护 | PASS | stale finish 生命周期竞争修复已实现；Host、TSan、重复运行和固件构建证据见 §2.2；2026-12-07 ZCode 只读独立复核未发现阻断项；设备验证不作为功能完成阻塞条件。 |
| CMD-04 | P1 | status 响应快照化 | PASS | 04a/04b/04c 实现完成并通过静态复核；固件构建 PASS @9415；现有 Host 回归不直接覆盖 `cmd.c` 构建器，按功能收口口径不作为阻塞。wire golden、栈/HWM、RACE/T4、设备验证保留为独立验证项；契约中的 `network.status` 字段名已按实际 wire 修正。 |
| CMD-05 | P1 | config/profile 全局锁序 | PASS | 当前树静态复核确认偏序 `J → C → P` / `J → P`，未发现 `C/P → J` 反向边；C/P/W 递归属性保持。持锁时长测量独立归 CMD-14，不作为本项阻塞；CMD-06 必须继续遵守锁序和递归约束。 |
| CMD-06 | P1 | 网络异步事务迁移到 `cmd_net_txn.c` | TODO | 等待阶段 A 相关风险与验证收口；迁移不得改变状态机、owner、generation、cleanup 和锁序 |
| CMD-07 | P1 | 普通网络命令迁移到 `cmd_net.c` | TODO | scan/profile/reconnect/status 行为及权限保持一致 |
| CMD-08 | P1 | 状态构造迁移到 `cmd_status.c` | TODO | device/network/gpio/uart 字段及快照语义保持一致 |
| CMD-09 | P2 | GPIO 控制共享 helper | PASS | 新增 `main/cmd_gpio.c` 共享 apply/toggle helper；`led/relay set/toggle` 与 `io.set` 统一走该路径。`tests/cmd_gpio` 7/7 PASS；当前候选 ESP-IDF build 1208/1208、0 error（4 条既有 uart warning）；未操作设备。 |
| CMD-10 | P2 | 配置命令迁移到 `cmd_config.c` | TODO | domain/patch/effect/权限/事务 guard 保持一致 |
| CMD-11 | P2 | UART/IO/data 命令迁移到 `cmd_device.c` | TODO | 命令协议、错误码和来源权限保持一致 |
| CMD-12 | P2 | CMD 内部重复 helper 与旧 wrapper 清理 | TODO | 先核对全仓调用者；再评估 owner 映射、domain 白名单、管理员密码校验命名等重复点；无调用证据前不删除 |
| CMD-13 | P2 | 收敛 `cmd.c` 入口职责 | TODO | 仅保留 context、policy、分发和统一收尾；以实际代码结构为准更新 README |
| CMD-14 | P1 | 测量 `apply_async` 持 job 锁跨 NVS 的时间 | TODO | 先定义测量方法并取得相应授权；测量前不得缩短锁区 |
| CMD-15 | P1 | MQTT 运行态读取 `s_config` 的一致性 | TEST_PENDING | R1/R2/R4、restart/defer 原子交接和 POKE 过时取消已实施；C15-1 PASS。C15-2 整体仍为 PARTIAL：BUSY 本轮 `NOT_REPRODUCED`（不代表已修复），设备侧 attributes/telemetry 来源与 begin/trial/terminal hook 目标仍为 `NOT_COVERED`（来源判据的 Host selftest 已 PASS）。分项证据见 §2.4。 |

## 2. 当前未关闭事项与推进依赖

**DP 专项 · 三路数据转发**（2026-12-20）。[PR #13](https://github.com/283879311/iothub/pull/13) 已合入主线。[方案与验收用例](../design/data-pipe-plan-20261219.md) 记录设计，进度只在此更新。DP 编号独立于原 CMD 事项，既有验收结论保持不变。

| ID | 顺序 | 交付事项 | 状态 | 完成判据 |
|---|---|---|---|---|
| DP-01 | 首项 | MQTT 接收分片重组 | IMPLEMENTED | `91170096` 第六轮 Host 覆盖 RPC、二进制边界、异常分片及恢复。自定义 MQTT 4096 B 双向真机回归通过，待独立审查。 |
| DP-02 | 第二步 | 分源队列、整条入队与丢弃统计 | IMPLEMENTED | `df582d86` 第六轮 Host 覆盖分源容量、入队、扇出及并发。第四轮过载恢复和第六轮双向并发回归通过，待独立审查。 |
| DP-03 | 第三步 | 上位机可配置的三通道数据路由 | IMPLEMENTED | [`8b09f413`](https://github.com/283879311/iothub/commit/8b09f41391f152c76fe990186b5e5951a3e450fa) · Host 64 种路由、并发切换、独占拒写、回环恢复、模拟保存失败与回读、Contract 检查及 ESP-IDF 构建通过。BLE、自定义 MQTT 及 TB 双向 RPC 真机配置与回读已有记录，待独立审查及 F10 断电保持验证 |
| DP-04 | 第四步 | 上位机配置 UART 串口参数（BLE、MQTT） | IMPLEMENTED | [`0ec91434`](https://github.com/283879311/iothub/commit/0ec914343f90c26fc9023725695b48ec3131b187) · Host 覆盖 BLE、两种 MQTT RPC、保存与驱动回读、失败路径和 100 组并发写入，Contract 检查及 ESP-IDF 构建通过。真机验证改参、计划重启、重连和串口双向实收通过，待独立审查。F10 另列 |
| DP-05 | 联调 | 三通道数据网关功能联调 | TEST_PENDING | 第十一轮整合回归与主线 RC 冒烟通过。第十轮 UART1→BLE 首差未复现、根因未定。D1–D5 在各自场景通过。待验证 F10 断电保持及 R-03 断链积压。[验收报告](../reports/DP05_三通道数据网关真机功能验收报告_2026-12-19.md) |
| DP-05A | 修复 | UART1 发送缓冲暂满与长消息截断 | IMPLEMENTED | C8E4 第三、四轮 115200 和 9600 的 UART1↔MQTT 长消息及积压切换通过。第三轮 O1 保留，第四轮未复现。已归档至 `dac39893`，待独立审查。 [验收报告](../reports/DP05_三通道数据网关真机功能验收报告_2026-12-19.md) |
| DP-05B | 修复 | MQTT 聚合重叠、outbox 暂满与重复定位 | IMPLEMENTED | 第三、四轮 E01A/B 每环各 100 轮通过，第四轮每环 MQTT 目标实收与 `dp_enq_bytes` 增量均为 60000 B。已归档至 `dac39893`，待独立审查。 [验收报告](../reports/DP05_三通道数据网关真机功能验收报告_2026-12-19.md) |
| DP-06A | 修复 | D5 BLE 数据通知资源不足与部分发送 | PASS | 2026-12-20 C8E4 / `a86e6ce8f` 第四轮通过，D5 复验关闭。MQTT、UART1 到 BLE 各 30/30，反向各 10/10，F05、F06、E01、E02 通过。归档提交 `57affb28`。 [验收报告](../reports/DP05_三通道数据网关真机功能验收报告_2026-12-19.md) |
| DP-06B | 修复 | D3 BLE 长连接及连接参数协商 | PASS | 2026-12-20 C8E4 / `15930a89a` 第五轮 Run2 在 45 ms / 0 / 420 ms 原参数下连续连接 1806.706 秒，无意外断链、重连或重启。D3 复验关闭。证据 `7829c67b`，脚本 `b0b27481`。归档提交 `ea30faf1`。[验收报告第 15 节](../reports/DP05_三通道数据网关真机功能验收报告_2026-12-19.md) |
| DP-07 | 适配 | D4 ThingsBoard 双向 RPC | PASS | 2026-12-20 C8E4 / `7c370682c` 第六轮平台包装真机验收通过，D4 关闭。原生 TB MQTT v1 由 Host 覆盖。证据 `6a2ea927`，脚本 `c9d86127`。归档提交 `853b25b0`。[验收报告第 16 节](../reports/DP05_三通道数据网关真机功能验收报告_2026-12-19.md) |
| DP-07A | 修复 | CR-01 跨订阅、CR-02 串口接收与短读合并 | PASS | 2026-12-20 C8E4 / `d6e3ffbab`。第七轮入口溢出保留，第八轮 UART1→BLE 优先项 30/30，入口溢出和 BLE 丢弃均为零。CR-01/02、F05/F06、E01A/B 通过。归档 `6058e07b`，证据 `34673be5`，脚本 `b8ad3a0b`。[验收报告第 18 节](../reports/DP05_三通道数据网关真机功能验收报告_2026-12-19.md) |
| DP-07B | 修复 | CR-03 MQTT 发送隔离、CR-04 低速串口等待预算 | PASS | 2026-12-20 C8E4 / `9a7f2504c`。CR-03 Host 阻塞注入通过，真机并发压力 2/2 字节一致，未证实双向本地收发均早于 MQTT 收齐。CR-04 四档 8N1 下行各 4096 B 通过。归档 `da134461`，证据 `cd441998`，脚本 `29066530`。[验收报告第 19 节](../reports/DP05_三通道数据网关真机功能验收报告_2026-12-19.md) |
| DP-07C | 回归 | 整合候选复验 | PASS | 2026-12-20 C8E4 / `9a7f2504c` 第十一轮 A–F 通过。六向 18/18、CR-03 三端采时 3/3、切换与断链 21/21、E01A/B 各 50/50、TB 远程改参与 601.904 s 观察通过。第十轮原首差未复现，未判定修复。证据 `87eabd5a`，脚本 `050d40ce`。[验收报告第 20、21 节](../reports/DP05_三通道数据网关真机功能验收报告_2026-12-19.md) |
| RC-16fe94a7 | 冒烟 | 主线正式候选 | PASS | C8E4 / `1cb358125`。Host 23/23、六向 18/18、两环各 10/10、TB 改参恢复及 601.293 秒观察通过。证据 `69b2d719`，脚本 `9dd1190c`。见[RC 真机冒烟验收](../reports/RC_16fe94a7_真机冒烟验收_2026-12-20.md)。 |
| R-01 | P2 | UART 运行态计数 | PASS | 2026-12-21 C8E4 / `1.3-24485527-dirty` / `741022d8d`。Host 6/6 与 23/23、干净构建、镜像校验及 A–G 真机通过；`rx_sequence` 按驱动非空读取递增（4096 B 增量 47），直写/转发并发快照无交叉覆盖，MQTT 独占拒写统计不变。证据 `92effdb3`，脚本 `979d7076`。见[R-01 验收报告](../reports/R-01_UART运行态统计验收_2026-12-21.md)。 |
| R-02 | P2 | 网关自动回归 | TODO | 将 `tests/data_pipe`、`tests/gateway`、`tests/uart_config` 接入 Host regression，验证 PR 检查实际执行三套用例。 |
| R-03 | P2 | BLE 实际断链时的积压 | PASS | 2026-12-21 C8E4 / `main@76a55005` / 复用 `1.3-24485527-dirty` / `741022d8d`。S1（2/5/2）与 S2（2/5/3）各连续 3 轮通过：每轮 `pipe[1].tx+drop=4096`、`drop=1536–1792`、`busy_timeout=0`，旧连接仅收到 256–512 B 前缀；重连静默 0 B、新 128 B BLE 精确；S2 UART1 旧 4096 B 与新 128 B 均精确；无重启/旧续发。初启控制台采集触发一次上电复位（在测试数据前）；attempt1/2 未建立积压记 `NOT_COVERED`，attempt3 回连解析失败，attempt4 脚本错误，均归档；正式为第 5 次执行。证据 `6d063b12`，脚本 `df967124`。见[R-03 验收报告](../reports/R-03_BLE实际断链积压验证_2026-12-21.md)。 |

1. **CMD-15（P1，`TEST_PENDING`）**：C15-1 已 PASS；C15-2 仍为 PARTIAL。2026-12-13 BUSY 诊断未复现 BUSY（`NOT_REPRODUCED`，不代表已修复）；POKE 过时取消路径已有限定范围的设备 PASS，但 FORCED/defer 设备路径及原始 attributes/telemetry 与 hook 目标覆盖仍未闭环。完整分项和历史尝试见 §2.4，以及 [BUSY 诊断执行记录](../reviews/CMD/C15-2_BUSY诊断设备执行_2026-12-13.md)、[POKE 取消路径设备验证](../reviews/CMD/C15-2_poke_restart取消设备验证_2026-12-13.md)、[poke restart 观察](../reviews/CMD/C15-2_netcheck_poke_restart观察_2026-12-13.md)。
2. **CMD-14（P1，`TODO`）**：先定义 `apply_async` 持 job 锁跨 NVS 的测量方法并取得相应授权；完成测量前，不因主观判断缩短临界区。
3. **CMD-06～CMD-08、CMD-10～CMD-13（P1/P2，`TODO`）**：属于后续模块边界/职责收敛事项，不作为当前必须并行启动的工作。实施前先核对真实调用者、锁序、owner、generation、cleanup、权限和 wire 行为；每次只做一个可验收增量，不把纯文件迁移与行为修改混在同一变更中。

CMD-01/02/03/04/05、CMD-09 的当前状态见 §1 状态表；M2-01/02/03 合入详情见[固件 1.3 文档维护基线](../baseline/固件1.3文档基线_2026-11-18.md)。这些已完成事项不再重复列为未关闭事项。

10. **BLE Central/GATTC 遗留清理**：已通过 PR #12 合入 `main`（merge commit `063055b9`，head `b17efc66`）。删除未使用的 Central/GATTC 运行时（`bt_gattc_nimble.c` 800 行、`bt_gattc.h`、peer test 入口及兼容读取），保留 GATTS/NUS/认证/看门狗/断连恢复；配置层保留 `BT_ROLE_CENTRAL` 归一化。证据：引用检查无残留、Host CI PASS、build `1.3-b17efc66`/`f1886ab47`（GATTC 符号 0、GATTS 60、NUS 12）；`DEVICE = NOT_RUN`，手机端四特征验收与 BLE 韧性验收仍待完成。

11. **T5 V2 / OTA 立项**：T5 V2 方案 G2 技术审查通过（rev3），但 VBUS 硬复位需外接 USB-TTL 与独立供电、当前收益有限，2026-12-13 记为 `DEFERRED`；G3 未授权、未执行，广播 watchdog 静默故障保持 `NOT_COVERED`。2026-12-13 的 OTA 立项草案已归入历史，当前范围见上表 OTA-01 至 OTA-04。

### 2.1 P0 正式状态与关闭路径

> 本小节是 P0 正式状态、关闭路径、处置词表和关闭条件的唯一维护入口；阶段性基线 §2 仅提供审核依据和技术解释。

当前 P0 处置：`CLOSED`（2026-11-26 按路径 A 关闭）。

**2026-11-26 关闭记录（路径 A）**

- CMD-02 阶段 3 PASS：r1–r7 的 C2-1/C2-2/C2-3 absent/C2-4 均 PASS；C2-3 `got_ip` NOT_COVERED，整体 PARTIAL 按授权接受；
- CMD-03 PASS：2026-11-25 独立评审，见 CMD-03 行；
- P0 处置改为 `CLOSED`；CMD-15 仍 `TEST_PENDING`（P1，非路径 A 前置条件），不得隐式带过。

处置值：`OPEN` / `CLOSED` / `CLOSED_WITH_RISK_ACCEPTANCE`。

**路径 A：测试闭环**

1. CMD-02 阶段 3 设备回归完成并 PASS；
2. CMD-03 约定验收范围完成并 PASS：
   - Host T01–T23：23 PASS + T09a EXPECTED，0 failed；
   - 设备侧 200 ms：完成并通过；
   - 设备适用性/可复现性：T01–T12、T14–T18、T20–T23 按 Host 证据验收；设备侧明确标记为不可完整复现，不要求设备实测，也不得计为设备 PASS；这些项目不列入路径 A 的设备补测清单；
   - 路径 A 的设备侧补测要求：设备侧 200 ms 验收通过。T13/T19 已完成 2026-11-25 clean-cycle 设备侧验收，不再列为剩余补测项；
3. 台账记录 P0 处置为 `CLOSED`。

**路径 B：正式风险接受**

1. CMD-02 阶段 3 设备回归完成并 PASS；CMD-02 不在本路径豁免；
2. CMD-03 未覆盖项逐项记录为“范围豁免/风险接受”，包括缺口、影响、责任人、期限和重新开启条件；
3. 风险接受尚未完成审批和记录时，CMD-03 保持 `IN_PROGRESS`；正式批准并完成记录后，CMD-03 标记 `DEFERRED` 并关联风险接受记录；CMD-03 不得标记 `PASS`；
4. 台账记录 P0 处置为 `CLOSED_WITH_RISK_ACCEPTANCE`。

**状态约束**

- 路径 A/B 互斥，不得混用。
- `PASS` 只适用于路径 A 中完成的测试闭环。
- `CLOSED_WITH_RISK_ACCEPTANCE` 是 P0 处置结果，不是 CMD 任务状态，也不是测试 PASS。
- 当前 P0 处置为 `CLOSED`（2026-11-26 路径 A 已记录）。

### 2.2 CMD-03-R1 实现与验证分项状态

> 本小节拆分 CMD-03-R1 的实现、回归、构建、审查和设备验证状态；不得用 Host PASS 代替设备验收。CMD-03-R1 是 2026-11-26 原 P0 关闭后的补充修复项，不重新打开原 P0 处置记录。

| 维度 | 状态 | 说明 |
|---|---|---|
| 代码实现 | `IMPLEMENTED` | `fix(operation): converge stale finish to cleanup_failed`；候选分支 `b39085e1`，原始实现提交 `559902c`，patch-id 相同。 |
| Host 回归 | `PASS` | `tests/operation_host run` 与 `finish_stale run` 通过；覆盖 stale finish、`FAILED/CLEANUP_FAILED`、终态不可重新激活、旧 generation 不影响新 operation、finish 回调并发。`finish_stale` 另以 TSan 构建运行通过，同一场景连续 50 次 PASS。 |
| 固件构建 | `PASS @ 9415e40a` | 1207/1207，0 error，4 条既有 `main/uart.c` warning；`main/` 树为 `7c90e3bf...`。后续文档/CI 提交未改变 `main/`。 |
| 独立代码审查 | `PASS` | 2026-12-07 ZCode 只读复核 `b39085e1` 的 `main/operation.c`、`main/operation.h` 和 `tests/operation_host/finish_stale`；未发现阻断项（[复核记录](../reviews/CMD/CMD-03-R1_独立代码复核_2026-12-07.md)）。该复核不等于 PR #5 的外部人工审阅。 |
| 设备验证 | `NOT_REQUIRED_FOR_FUNCTION_COMPLETION` | 作为独立现场验收项保留；如执行，单独记录，不反向阻塞本项功能关闭。 |
| 功能关闭 | `PASS` | 2026-12-07 关闭；PR #5 的外部审阅与合并门禁另行保持。 |

结论边界：

- Host PASS 只证明 Host 覆盖路径，不得扩大解释为设备验收 PASS。
- 本项功能完成以旧任务隔离、终态收敛、清理责任、并发回归和固件构建证据为依据；不要求为关闭本项增加串口、刷机、长稳或硬件前置条件。
- 设备验证如安排，按独立现场验收记录处理，不改变本项的代码实现结论。

### 2.3 CMD-04 分项状态与收口边界

> 本小节只记录 04a/04b/04c 的静态复核和证据缺口；不把设计清单描述为已验收，也不把现有 Host 套件未覆盖的构建器标成 PASS。

| 维度 | 状态 | 说明 |
|---|---|---|
| 04a operation_status | `PASS` | `app_cmd_net_op_status_capture` 在单次 job 锁内复制值快照，锁外构建；`st.id` 二次比对面已保留。 |
| 04b network_status | `PASS` | runtime/config/mqtt 分域捕获，trial 对象创建后才执行 trial_ready；构建段在锁外，键序按设计保留。 |
| 04c execute_method 内联段 | `PASS` | trial 状态响应与 apply patch 的锁内值复制已实现；password 栈/堆副本按既定擦除点处理；同步 tryconnect 分支为已记录不可达路径。 |
| 固件构建 | `PASS @ 9415e40a` | 1207/1207，0 error，4 条既有 `main/uart.c` warning；后续文档/CI 提交未改变 `main/`。 |
| Host 回归 | `PASS（现有套件）` | 现有 Host 套件通过，但没有直接覆盖 `app_cmd_net_operation_status` / `app_cmd_build_network_status` 的 JSON 构建。 |
| wire golden 与字段核对 | `SEPARATE_VALIDATION` | 历史行为保留 `mode` 等既有键；无当前 CMD-04 golden。作为独立 wire 验证项，不阻塞功能关闭。 |
| 栈/HWM 与锁实测 | `SEPARATE_VALIDATION` | 04a/04b 设计要求的栈水位、任务 HWM、锁内耗时实测保留为独立资源验证。 |
| 设备/RACE/T4 | `SEPARATE_VALIDATION` | 未执行串口、烧录、RACE-01/02/03、T4；保留为独立现场验证。 |
| 契约文档字段名 | `PASS` | `contract/v1/commands.json` 的 `network.status` 已按当前及历史 wire 修正为 `mode`；未改变固件输出；原 `net_mode` 文字属既有文档差异。 |
| 功能关闭 | `PASS` | 按代码/静态审查、锁边界、构建和现有 Host 回归关闭；上述独立验证不回写为已通过。 |

边界：

- `docs/design/CMD/CMD-04a...`、`CMD-04b...` 和 CMD-04 总纲已转为 `HISTORICAL` 已实施设计依据；本台账的 `PASS` 是功能实现收口，不等于 wire 或设备验收通过。
- `main/cmd.c` 的 apply COMMITTING 持锁段继续按设计 §3.4 保留，不因 CMD-04 收口而移动。
- 04c 同步 tryconnect 分支属于已记录的 v1 不可达路径，不得写成 wire 真机 PASS。
- `network.status` 的 `net_mode`/`mode` 契约文档差异已按实际 wire 修正为 `mode`；本次未改变固件输出。
- Host 构建通过不等于 wire 字段兼容或设备验收通过。

### 2.4 CMD-15 / C15-2 来源覆盖

| 维度 | 状态 | 说明 |
|---|---|---|
| C15-1 | `PASS` | r3/r5 设备轮次已完成；证据保持原范围。 |
| C15-2 attributes/telemetry 来源判据 | `PASS（Host selftest）` | `cmd0215_stage3_v9.py` 的 C15-2 判据不再从 attributes 读取 `sta_has_ip`；attributes 只断言 `net_mode/sta_ssid/sta_ip/uart_baudrate`，`sta_has_ip` 由同一窗口 `network.status` 提供。新增 T32/T33，selftest 33/33。 |
| C15-2 设备验证（2026-12-08，历史尝试） | `FAILED_ATTEMPT` | 2026-12-08 对 65D8（候选 `1.3-a21c3363` / `27ed883f0`）执行 C15-2-only：身份、基线、前置就绪和 attributes 订阅 PASS；`network.tryconnect` 返回 `busy`，未取得 operation_id，按停止条件未重试。C8E4 已烧写但未执行测试；两板 app 均已恢复。原始 `NOT_COVERED` 保留。 |
| C15-2 POKE 取消路径设备验证（2026-12-13） | `PASS（限定路径）` | 65D8 / `1.3-a80193a1` / `11f02d169`：单次错误口令 tryconnect；ENSURE+POKE 合并通知在 MQTT 连上后 `restart skipped: poke target already connected`，无额外重建/断连；302 GOT_IP→MQTT 5.62 s；恢复原始固件。仅覆盖 POKE 过时取消路径。 |
| C15-2 BUSY 诊断设备执行（2026-12-13） | `PARTIAL（限定执行）` | 65D8 / `1.3-d5626ef8`：tryconnect 受理（非 busy）→ `failed/wrong_password` 16.1 s、stages snapshot；STA 49.5 s / MQTT 56.3 s 恢复；`C15_BUSY_DIAG` 0 行（`NOT_REPRODUCED`）；attributes/hook 仍 `NOT_COVERED`。 |
| C15-2 FORCED 设备路径 | `NOT_COVERED` | 配置变更强制重建仅 Host/source 覆盖，未做设备验证。 |
| C15-2 defer 设备路径 | `NOT_COVERED` | defer/pending 交接仅 Host 模型覆盖，本轮设备未覆盖。 |
| BUSY 根因假设（只读） | `UNCONFIRMED` | 较早的串口时间线曾指向 `MQTT_RESTART_ACTIVE`（当时判断为高概率）；但 2026-12-13 诊断未触发 BUSY，`C15_BUSY_DIAG` 为 0 行，未形成 branch-level proof。该假设不是已确诊根因，也不能据此写成 BUSY 已修复。 |
| busy 行为 Host 验证 | `PASS` | 新增 `tests/operation_host/defer_busy`：defer begin 返回 `ESP_ERR_INVALID_STATE` 时 start 被拒绝、无 operation；恢复 `ESP_OK` 后同一路径可创建 operation。7/7 PASS；完整 `tests/operation_host run` PASS。 |
| CMD-15 整体 | `TEST_PENDING` | C15-1 PASS 与来源判据修复已记录；C15-2 设备验证失败尝试，尚未形成有效整体 PASS；2026-12-13 BUSY 诊断执行 PARTIAL（`NOT_REPRODUCED`，不代表 BUSY 已修复），POKE 取消路径设备 PASS（见 CMD-15 行）；C15-2 整体仍 PARTIAL。 |

边界：

- v9 仍为退役 full stage3 harness；本轮只修复 C15-2 的来源判据并增加 mock 自测。
- 2026-12-08 的设备尝试仅覆盖 65D8 到 `busy` 为止；C8E4 未执行测试，不能把烧写成功当作 C15-2 结果。
- `busy` 的只读时序证据指向 MQTT restart 活跃窗口（`HIGH_PROBABILITY`，尚未证实）；Host mock 已验证拒绝/释放行为。2026-12-13 已在 65D8 执行一次 BUSY 诊断，但 tryconnect 被受理、未进入 busy，`C15_BUSY_DIAG` 为 0 行；因此 branch-level BUSY 根因仍为 `NOT_REPRODUCED`，不代表 BUSY 已修复。
- `--selftest` 只证明 mock 控制流与字段来源判定，不证明 MQTT 回调时序、真实窗口或设备恢复。
- C15-2 原始 `NOT_COVERED` 不因本修复自动变成 `PASS`。
- 2026-12-08 的 `FAILED_ATTEMPT` 保留为历史尝试；2026-12-13 POKE 取消路径 `PASS` 仅限定该路径，FORCED/defer 设备路径未覆盖。

## 3. 必须保持的实现约束

- 命令名称、v1 envelope、参数、响应字段、错误码、来源白名单及权限行为默认不变；Contract 差异先报告，单独评审和授权。
- 网络事务的 owner、generation、幂等、TTL、cleanup、rollback、restart 顺序和状态迁移是保护契约。
- operation 的 `s_ops_mux` 临界区保持短小；回调在锁外执行；`expiring`、generation 和 running 回收闸不得在普通重构中改变。
- 网络 job 锁 `J`、配置锁 `C`、profile 锁 `P` 的已知偏序为 `J → C → P`（另有 `J → P`）；禁止引入 `C/P → J` 反向边。
- `J`、`C`、`P` 的递归属性是现有代码依赖；不得直接替换为普通 mutex。
- `config_apply_domain_apply()` 必须在配置锁释放后执行；不得在持有 profile 锁时调用会获取 config 锁的函数。
- `apply_async` 持 job 锁跨 NVS 写的持锁预算尚未测量；测量前不缩短锁区。
- 快照改造必须同时检查锁内分配、锁外字段完整性、失败路径、敏感字段生命周期、栈/堆资源和协议兼容；“锁内零 cJSON”不能替代完整响应验收。
- `device.status` 顶层字段与内嵌 network 段来自独立快照时，不承诺同一时刻原子一致；不得在文档中暗示更强保证。

## 4. 必要证据入口

- [CMD 架构与权限边界](../architecture/CMD共享命令架构与权限边界.md)：当前模块职责、生产注册表、来源白名单及认证/授权边界。
- [CMD-02/03 并发静态审查](../reviews/CMD/CMD-02_03_并发静态审查_2026-11-15.md)：字段所有权、operation 并发模型、expiring 窄窗口及历史未决项。历史 §2.4 的 `store_trial` 窄窗口发现保留原文；当前实现已由 `app_cmd_net_trial_store()` 所有权校验及 T01/T02 覆盖，不能再作为当前未决缺陷引用。
- [CMD-04 快照方案](../design/CMD/CMD-04_status快照方案_2026-11-14.md)：04a/04b/04c 的范围和总体约束。
- [CMD-04a operation_status 快照清单](../design/CMD/CMD-04a_operation_status快照清单与判定表_2026-11-14.md)：待实施设计和分支/资源验收要求。
- [CMD-04b network_status 快照清单](../design/CMD/CMD-04b_network_status快照清单与判定表_2026-11-14.md)：待实施设计、skew 和资源验收要求。
- [CMD-04c execute_method 快照记录](../reviews/CMD/CMD-04c_execute_method内联快照清单与判定表_2026-11-14.md)：已实施部分的字段/失败语义、敏感副本擦除及 P0 回归修正证据。
- [CMD-05 config/profile 锁序审查](../reviews/CMD/CMD-05_config_profile锁序审查_2026-11-15.md)：CMD-06 必须遵守的锁序和递归锁约束。
- [P0/P1 阶段性基线（2026-11-24）](../reviews/CMD/P0-P1阶段性基线_2026-11-24.md)：P0 关闭评估、H1-P1 设备覆盖分层及客户端 cleanup 审查输入。
- [MQTT 运行态与 config 同步复核](../reviews/MQTT/MQTT运行态与config同步复核_2026-11-15.md)：CMD-15 R1/R2/R4 及未决项。

## 5. 授权与验证边界

- 静态审查、代码修改、host tests、ESP-IDF 构建、设备/串口/BLE、烧录和 Flash 操作是不同授权范围；不得从“继续推进”推定高风险操作获批。
- 静态审查不等于行为验证；host tests 不等于 ESP-IDF 构建或真机验收；构建通过不等于设备回归通过。
- 每次实施只做一个可验收增量；提交前核对当前 `main`、源码基线、调用者和工作区。
- 只有对应范围的原始证据齐全，才能把任务标为 PASS。执行方报告与仓库可复核日志应明确区分。
- 文档整理不修改源码、Contract、测试代码、设备状态或既有测试结论。
