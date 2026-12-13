# CMD 当前任务台账（固件 1.3）

> 文档状态：CURRENT。源码核对基线见 [固件 1.3 文档维护基线](../baseline/固件1.3文档基线_2026-11-18.md)；任务台账只保留证据提交/短 SHA，不维护全局源码基线 SHA。
>
> 本文只维护 CMD 当前任务状态、未完成事项、关键实现约束和必要验证证据。历史交接、申请修订过程和重复审查叙述不在此累计。当前命令行为以源码及 `contract/v1/` 为准；Contract 仍为 `1.1-draft`。
> **状态唯一性：** 本文是 CMD 任务状态、优先级和关闭条件的唯一维护入口。CMD-02/03、CMD-04 系列、CMD-05 等专项文件只保存其对应的设计/审查/验证证据，不得另行维护当前任务状态；如与本文状态描述冲突，以本文为准。

## 1. 当前任务状态

状态含义：`TODO` 未开始；`REVIEWED` 静态审查完成；`IN_PROGRESS` 有未关闭的实施/验证工作；`IMPLEMENTED` 功能实现完成且 Host/构建证据齐备，独立审查或功能关闭未完成；`TEST_PENDING` 代码已改但指定验证未完成；`PASS` 必须有对应代码、测试和验收证据；`DEFERRED` 经明确决策暂缓。

| ID | 优先级 | 当前事项 | 状态 | 当前结论 / 关闭条件 |
|---|---|---|---|---|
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
| CMD-15 | P1 | MQTT 运行态读取 `s_config` 的一致性 | TEST_PENDING | R1/R2（`999db00`）及 R4（`8d7d768`）已实施；联合构建和 host tests 按执行报告通过；阶段 3 于 2026-11-26：C15-1 PASS（r3/r5），C15-2 NOT_COVERED（attributes/telemetry 字段来源冲突、时序抖动；v9 退役，需专项修正后重测）；整体保持 TEST_PENDING（[报告](../reports/CMD-02_15_阶段3设备回归结果_2026-11-26.md)）；R3/R5 未授权；2026-11-28 C15-2 **hook 路径**设备验证 PASS（仅限 hook 路径判据；C15-2 整体原始结论不变）：A0（生产固件，6000 ms 初始参数 60 s 无断链）+ A1（测试镜像 `1.3-65f6dbb`，真 300 s TTL）：pause_post_cleanup 进入/退出 11.15 s、暂停期第二次 tryconnect `busy`（`operation_id=null`）、终态 `expired/timeout/cleanup=ok`、`restore_persistent` 回滚、链路 362.9 s 无 0x222（[报告](../reviews/CMD/C15-2_hook路径设备验证_2026-11-28.md)；证据分支 `evidence/c15-a0-a1-20261128 @ 2e0d45e`）；C15-2 原始设备结论仍 NOT_COVERED，CMD-15 整体状态不变；2026-12-07 C15-2 来源判据已在退役 v9 harness 中修复（T32/T33，selftest 33/33，test-only）；2026-12-08 65D8 C15-2-only 尝试在 `network.tryconnect` 返回 `busy`，未取得 operation_id，按停止条件未重试；C8E4 已烧写但未执行测试，两板 app 已恢复，见 §2.4；2026-12-13 MQTT restart/defer 原子交接修复已实施（worker 在 apply 前同一 `app_mqtt_lock()` 内复检 `s_restart_deferred` 后才置 `s_restart_active`；快速 defer 分支也在同一临界区登记 pending；defer 优先时记录 pending 并跳过 rebuild；active 优先时 `defer_begin` 仍返回 `ESP_ERR_INVALID_STATE`），Host 交错测试与 build-only 通过；PR #7 已于 2026-12-13 合入 main（merge commit `56c2c536`）；CMD-15 仍为 `TEST_PENDING`，C15-2 设备结论不变；2026-12-13 C15-2 **BUSY 诊断**设备执行（65D8，诊断镜像 `1.3-d5626ef8`/`8a2dccd79`，`APP_C15_BUSY_DIAG`）：经授权将持久 Wi-Fi 改为 302，单次 tryconnect 受理（非 busy）→ 终态 `failed/wrong_password` 16.1 s、`stages_source=snapshot`，STA 49.5 s / MQTT 56.3 s 恢复；`C15_BUSY_DIAG` 0 行（BUSY `NOT_REPRODUCED`，不得写成已修复）；attributes 来源 `NOT_COVERED`、begin/trial/terminal hook 判据 `NOT_COVERED`；C15-2 整体 **PARTIAL**，CMD-15 保持 `TEST_PENDING`（[执行记录](../reviews/CMD/C15-2_BUSY诊断设备执行_2026-12-13.md)）；2026-12-13 POKE 过时取消（分支 `feat/c15-poke-restart-cancel-20261213`，修复 `a80193a1`、验证记录 `4e3f36db`）：Host 模型、source guard（29 项）、ESP-IDF 构建（`1.3-a80193a1`/`11f02d169`）与 65D8 真实恢复路径（ENSURE+POKE 合并通知在 MQTT 连上后 skip、无额外重建/断连）PASS；FORCED 配置变更与 defer 设备路径 `NOT_COVERED`；C15-2 仍 PARTIAL，CMD-15 保持 `TEST_PENDING`（[设备验证](../reviews/CMD/C15-2_poke_restart取消设备验证_2026-12-13.md)）；poke restart 独立观察（[观察](../reviews/CMD/C15-2_netcheck_poke_restart观察_2026-12-13.md)） |

## 2. 当前未关闭事项与推进依赖

1. **CMD-02 / CMD-15**：阶段 1 ESP-IDF fullclean/build 和阶段 2 host tests 于 2026-11-16 按执行报告通过。阶段 3 于 2026-11-26 执行 r1–r7：CMD-02 的 C2-1/C2-2/C2-3 absent/C2-4 每轮 PASS，C2-3 `got_ip` NOT_COVERED（整体 PARTIAL，按授权接受），判定 PASS；CMD-15 的 C15-1 在 r3/r5 PASS，C15-2 NOT_COVERED，整体保持 TEST_PENDING。证据：[阶段 3 报告](../reports/CMD-02_15_阶段3设备回归结果_2026-11-26.md)、[证据目录](../evidence/CMD-02_15_stage3_2026-11-26/README.md)。2026-11-28 补充：C15-2 **hook 路径**设备验证 PASS（仅限 hook 路径判据；C15-2 整体原始结论不变），A0/A1 判据见[报告](../reviews/CMD/C15-2_hook路径设备验证_2026-11-28.md)（证据分支 `evidence/c15-a0-a1-20261128 @ 2e0d45e`）；C15-2 原始设备结论仍 NOT_COVERED；2026-12-07 其 attributes/telemetry 来源判据已由退役 v9 harness 的 T32/T33 修复（selftest 33/33，test-only），2026-12-13 补充：C15-2 BUSY 诊断设备执行（65D8，诊断镜像 `1.3-d5626ef8`/`8a2dccd79`）：tryconnect 受理（非 busy）→ `failed/wrong_password` 16.1 s、`stages_source=snapshot`，STA 49.5 s / MQTT 56.3 s 恢复，`C15_BUSY_DIAG` 0 行（`NOT_REPRODUCED`）；同轮 POKE 过时取消修复已合入 main（`23ccf1af`），65D8 POKE 路径设备 PASS；attributes 来源与 hook 分支仍 `NOT_COVERED`，C15-2 整体 **PARTIAL**，CMD-15 保持 `TEST_PENDING`（[执行记录](../reviews/CMD/C15-2_BUSY诊断设备执行_2026-12-13.md)、[poke restart 观察](../reviews/CMD/C15-2_netcheck_poke_restart观察_2026-12-13.md)、[POKE 设备验证](../reviews/CMD/C15-2_poke_restart取消设备验证_2026-12-13.md)）。2. **CMD-01**：已闭环（`add93e7` + 构建 + BLE/MQTT 回归），状态转 PASS；证据见 [复测记录](../reviews/WIFI-OP-RESOURCE-RACE_CMD-01_设备复测记录_2026-11-22.md)。不能用 CMD-02/15 的联合 host 结果替代该结论。
3. **CMD-03**：H1-P1 已合入 `main`（本轮执行基线 `0e4d49c`；全局源码维护基线见 `docs/baseline/`，证据归档 `956afcd`）。Host `tests/cmd_net_job` 为 24 个可执行用例（T09 拆为 T09a/T09b）：23 PASS + T09a EXPECTED、0 failed，`tests/operation_host` S1–S5 各 50/50、断言 A1/A2/A3/A4/A5/A5h/A7 均 PASS（无独立 A6 断言）；ESP-IDF build 证据来自 `0e4d49c`（PASS），`956afcd` 仅证据文档合并。设备 65D8 / `1.3-0e4d49c` 的外部可触发 cancel、重复 cancel、BLE 断连 cleanup、持久恢复、网络/MQTT 恢复 PASS。阶段 A v2 clean-cycle 使用测试专用 helper 分支 `407be43`（未合入 `main`）完成设备侧 T13/T19 PASS、NVS 前后一致和生产 `main` `956afcd` 恢复核验（[证据](../evidence/CMD-03_phase_a_clean_2026-11-25/README.md)）。阶段 B WAIT200 于 2026-11-25 完成：空闲 10/10 + BLE 负载 10/10 PASS，全调用墙钟 200–210 ms，`T_max=250 ms` 已冻结；NVS 整分区不一致（仅 `phy/cal_data`），按 D1 记为系统管理数据例外，持久配置一致（[证据](../evidence/CMD-03_phase_b_wait200_2026-11-25/README.md)，[验收规范](../reviews/CMD/CMD-03_WAIT200与NVS验收规范_2026-11-25.md)）。T01–T12、T14–T18、T20–T23 按路径 A 以 Host 证据验收，设备侧 NOT_COVERED，不纳入设备补测。因此 CMD-03 已按路径 A 关闭为 `PASS`（2026-11-25 独立评审）；阶段 B 已按定义 A 关闭（限 WAIT200 测量与验收决策，见[规范 §4](../reviews/CMD/CMD-03_WAIT200与NVS验收规范_2026-11-25.md)）。
4. **CMD-04**：04a/04b/04c 的实现已完成静态复核，锁边界和字段映射未发现新的阻断问题；按本轮功能收口口径，代码/静态审查、构建和现有 Host 回归作为功能完成依据，wire golden、栈/HWM、RACE/T4 与设备验证列为独立验证，不反向阻塞功能关闭。对应 04a/04b 设计文件已转为 `HISTORICAL` 已实施设计依据；`network.status` 契约文档中的 `net_mode` 已按实际 `mode` 修正，见 §2.3；04c 同步 tryconnect 分支不得写成 wire 真机 PASS。
5. **CMD-05 / CMD-14**：CMD-05 的锁序静态审查已按当前树复核并收口为 `PASS`；未发现 `C/P → J` 反向边。CMD-14 的持锁时长测量仍为 `TODO`，测量前不得因“看起来持锁过久”直接缩短临界区；设备实测未执行。
6. **CMD-06 及后续模块迁移**：须等待相关锁契约、所有权边界和必要验证收口，再单独评审实施；不得把文件迁移与行为变化混在同一增量中。

7. **M2-01 静态 IPv4 校验**：已通过 PR #8 合入 `main`（merge commit `0c89ffaf`，基线 `e47b6765`）。规则：掩码连续且 /1–/30、ip/gateway 单播（排除 `0.0.0.0/8`、`127.0.0.0/8`、`224.0.0.0/4`、`240.0.0.0/4`）、同子网、互不相同、非网络/广播地址；失败仍返回 `invalid_config` 且不写 NVS。证据：Host `tests/config_validate` 36 项 PASS（本地）、ESP-IDF build `1.3-da837fd9` / `build_sha 35a5a3802`（本地）、GitHub Actions `Host regression` 六套件 PASS（不含新增测试）；`DEVICE = NOT_RUN`。M2-02（DNS 应用）与 M2-03（ARP 三态）未开始。

8. **M2-02 静态 DNS 应用**：已通过 PR #9 合入 `main`（merge commit `ba74c3cf`，head `f3b538f2`）。语义：空 DNS 槽写入 `0.0.0.0` 清除、非空写入并检查返回值、失败阶段 `static_set_dns`/`dhcpc_dns_clear`、DHCP 切换先清除；config 层 `empty_keeps` 不变。复审修正 `f3b538f2` 让静态 helper 使用调用方配置快照，LKG 恢复不再重读全局 `s_config`（同时覆盖 IP/GW/netmask）。证据：DNS Host 23 项 + source guard 6 项 + M2-01 回归 36 项 PASS（本地）、build `1.3-f3b538f2`/`46a083b58`（本地）、CI 六套件 PASS（不含新增测试）；`DEVICE = NOT_RUN`。source guard 为结构检查，不等于 LKG 故障恢复集成测试。M2-03（ARP 三态）未开始。

9. **M2-03 静态 IP 冲突三态**：已通过 PR #10 合入 `main`（merge commit `cfca2a2b`，head `b5cd876e`）。三态 `unknown/clear/conflict`；自身 MAC 读取失败、任务创建失败、未完成检查、DHCP 模式均为 `unknown`；`network.status.ip_conflict` 为加法字段。生命周期：代次在 GOT_IP 请求时捕获，发布/补探测前复核静态模式/代次/链路，旧 worker 结果丢弃（在途探测不立即取消，但结果不会发布）。证据：Host 10 项 + source guard 20 项 + 回归 PASS（本地）、build `1.3-b5cd876e`/`f624ace37`（本地）、CI 7 套件 PASS；`DEVICE = NOT_RUN`。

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
| busy 根因（只读） | `MQTT_RESTART_ACTIVE / HIGH_PROBABILITY` | 串口时间线显示 tryconnect 前约 0.8s 发生 `MQTT_EVENT_DISCONNECTED` 和 `mqtt restart attempt`，随后 MQTT 重连；`app_operation_start_with_finish` 调用 `app_mqtt_defer_restart_begin()` 时 `s_restart_active` 仍为真，返回 `ESP_ERR_INVALID_STATE`，在 cmd_net_job 映射为 `busy`。没有 evidence 指向 operation/trial 残留；不是已确认的固件缺陷。`BRANCH_LEVEL_PROOF = PENDING`。 |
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
