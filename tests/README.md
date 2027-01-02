# 主机侧测试入口

> 文档状态：CURRENT  
> 本页只列仓库中实际存在的测试目标；不包含设备烧录或现场操作授权。

主机侧检查不需要设备或烧录：

```bash
# Token 生命周期与临界区审计
make -C tests/token_store run
make -C tests/token_store audit

# 已保存 Wi-Fi 试连（Linux、Python 3、pthread、已准备的 managed cJSON）
make -C tests/profile_try run
# WIFI-02 还覆盖两种验证模式、重放、BLE 在线恢复、链路快照和 ThingsBoard 属性。
# 运行 monitor.py 提取的生产监控逻辑，时钟、无线事件及存储使用 Host 桩。
# 同时运行下方 tests/netcheck，覆盖 DNS/TCP 超时和 MQTT 拒绝、恢复。
# 开放网络正式提交、存储失败及普通配置隔离由下方 uart_config 用例覆盖

# 统一命令上下文
make -C tests/cmd_context run

# MQTT 事件身份与错误分类
make -C tests/mqtt_event_guard run

# MCU-01 UART2 独立指令链路（依赖见下文）
make -C tests/uart2 run

# 三通道数据网关（依赖见下文）
make -C tests/data_pipe run routes
# M1-12 同时覆盖 BLE 条件写、100 对并发、模拟 NVS 读写与重启、回退和出厂实例变化。
make -C tests/uart_config run
make -C tests/gateway run
python3 tests/data_pipe/test_routes_contract.py
python3 tests/uart_config/test_contract.py

# CMD-09 GPIO shared apply/toggle helper
make -C tests/cmd_gpio run

# CMD-03 network job/trial ownership
make -C tests/cmd_net_job run

# Operation expiring 窄窗口与可证伪性
make -C tests/operation_host run
make -C tests/operation_host falsify

# C15-2 test-only hook/defer 诊断矩阵
make -C tests/c15_hook run

# Wi-Fi owner 状态机
make -C tests/wifi_owner run

# Cleanup obligation registry / release proof
make -C tests/cleanup_obligation run

# netcheck 策略
make -C tests/netcheck run

# 静态 IPv4 跨字段校验（M2-01）
make -C tests/config_validate run

# 静态 DNS 应用计划（M2-02）
make -C tests/sta_dns_plan run

# 静态 IP 冲突三态（M2-03）
make -C tests/ip_conflict run

# S6 操作门禁脚本
python3 tests/s6_gate/test_gate.py

# C 语法检查（复用 build/compile_commands.json，需先在完整 IDF 环境构建过一次）
python3 tests/syntax_check.py --strict main/auth_token.c main/ble_cmd.c main/cmd.c

# v1-only 工具/当前文档防回退
.venv-bleak/bin/python tools/ble_p0/check_v1_only.py
```

以上目录和 Makefile 均以当前仓库树为准。此页不再引用不存在的 `cmd_policy`、`cmd_cfg_txn`、`cmd_error` 测试目录。

## DP-05 三通道 Host 联调

从仓库根目录执行上述网关命令。需要 Linux、C11、pthread、GNU Make、timeout、Python 3 和 OpenSSL 开发库。默认使用已配置的 `managed_components/espressif__cjson/cJSON`，也可以指定 `CJSON_DIR` 为 cJSON 源码的绝对目录。仅生成本地测试产物，无需网络、串口或设备。

- `tests/gateway` 使用生产配置事务、v1 改参分支、MQTT 分片和收发函数、BLE 通知分片、UART 收发任务及数据管道。通过 `paths.py` 提取依赖 SDK 的函数体，配置入口与 DP-04 共用测试环境。模拟 NVS、时钟、重启调度、无线和 UART 驱动。OpenSSL 代替 SDK 的 Base64 编解码，覆盖合法测试向量。
- 对两种 MQTT 后端分别跑六个方向和 20、256、600 B 载荷，逐字节比对所选出口并确认其他出口为空。100 轮并发每路各发送 600 B，同时提交未变的串口参数。检查丢弃与恢复、回环断开、跨路由分片、历史属性、发送乱序、模拟启动加载和 UART 单读者。
- MCU-01 需要 Linux、C11、pthread、Python 3 和已准备好的 cJSON。仅写 tests/uart2/build，不访问真实设备。编译实际注册表、提取的 cmd.c 分支、UART2 处理和 STC 参考代码，模拟 UART 和时钟。标准输出应有 4 条 PASS MCU-01，覆盖参数、来源、收发、错误恢复、并发及 Contract。执行方记录 stdout 和退出码。未验证手机、实际 UART 时序、STC 编译环境或平台。硬件验证见 [MCU-01](../docs/protocol/MCU-01_UART2.md)。
- OTA-08 复用 OTA-01 的三种构建和 OTA-03 安装构建，检查 `PASS OTA-08 initial metadata loss`。模拟在线无 PUBACK、首次入队失败、过期编号、有效回复停止重试、连续超时、实时目标取代和断开清理。镜像注入使用与应用版本一致的 `OTA_TEST_VERSION`。
- OTA-06 校验版检查进度分档、短尾块与空结束块。安装版复用下方安装命令，检查已写字节、平均速率、故意拒收 25% 进度事件、重复块和标准状态隔离。可在命令前加 `OTA_TEST_IMAGE=/绝对路径/iothub-esp32-1.3.3-ota.bin OTA_TEST_VERSION=1.3.3` 注入实际应用文件。大镜像应出现 `PASS OTA-06 0..100`，校验版应出现 `PASS OTA-06 hash-only`。分区、重启与回滚均为模拟。
- OTA-04 复用下方 OTA-03 安装命令。合成满槽与实际离线样例分别执行一次，均应出现 5 条 `PASS OTA-04`。覆盖 NVS 写入、提交和回读失败，旧槽失败抑制与换包，刷新超时，服务启动与当前连接判据，SDK 确认重试，终态 PUBACK，错误 ELF、120 秒超时及撤销。测试直接驱动生产事务函数并模拟重启后的分区、镜像描述和时间。未在 Host 执行真实 Bootloader、任务调度或设备 Flash 操作。
- OTA-03 安装模式使用 `make -C tests/gateway run BUILD=build-install EXTRA_FLAGS="-DAPP_TB_OTA_INSTALL=1 -DCONFIG_APP_TB_DEVICE_BINDING=1"`。默认模拟 1966080 B；用 `OTA_TEST_IMAGE=/绝对路径/iothub.bin` 作为环境变量可额外验证 1.3.0 ESP32 样例应用的真实文件布局及内容。依赖同 OTA-02。检查 4 条 `PASS OTA-03` 及最终网关 PASS。只在 Host 内存模拟备用槽、SDK 失败及重启记录，芯片、描述区、长度、摘要、撤销与换包使用生产判定逻辑。未运行真实 Bootloader 和 ESP 镜像校验算法。只在 BUILD 目录生成产物，保留退出码、镜像摘要及输出。
- OTA-02 复用下方 OTA-01 的三种 gateway 构建。Host 需要 C11、Python 3、pthread、OpenSSL 开发头及本地 cJSON。仅生成 BUILD 产物。OpenSSL EVP 替代目标 PSA 接口，模拟 MQTT 订阅、发送、分片和时钟。检查两条 `PASS OTA-02`，覆盖 1、2048、4097、1190000、1966080 B 二进制流，空尾块、重试耗尽、换包、撤销、过期快照、订阅顺序及断线。按断言核对摘要、请求与计数，未选 BLE、UART 和业务 MQTT 输出须为零。保存退出码和 stdout。此测试不验证平台实际投递、目标 PSA 性能或 Flash 行为。
- OTA-01 运行 `make -C tests/gateway run`，并按下方 M1-11、M1-05 命令分别覆盖固定 Token 和临时授权构建。检查 `PASS OTA-01 TB identity, SUBACK, snapshot isolation, stale replies and metadata gates`。使用本机模拟分区与 MQTT SDK，覆盖版本遥测、拒绝订阅、快照与业务隔离、错号、重复、元数据格式、外部 URL 与超容量。仅在 BUILD 目录生成 Host 产物，不连接真实设备、平台或写 Flash。见 [OTA 验收边界](../docs/design/OTA/ThingsBoard_MQTT_OTA_2026-12-30.md)。
- M1-11 运行 `make -C tests/gateway run BUILD=build-device EXTRA_FLAGS=-DCONFIG_APP_TB_DEVICE_BINDING=1` 和 `python3 tests/gateway/test_cloud_contract.py`，核对登录来源、改密、同步和固定 Token 返回条件。使用模拟数据，无设备和平台连接。2026-12-27 已在 C8E4 真机和 ThingsBoard 测试实例完成命令派发、固定 Token 自动绑定、断链切换与重开恢复验证。
- M1-05 保留默认关闭模式，另跑 `make -C tests/gateway run BUILD=build-bind EXTRA_FLAGS=-DCONFIG_APP_TB_TEST_BINDING=1` 与 `python3 tests/gateway/test_cloud_contract.py`。分别核对六项与七项请求，测试出厂密码、错误目标、普通查询和持久化隔离、旧 BLE 会话拒发。完整命令派发和真实断链需真机验收。
- M1-04B 复用 `make -C tests/gateway run`。期望 `PASS M1-04 cloud sync, cached BLE fields, stale replies and historical data isolation`。覆盖生产接收及缓存模块，NVS、SDK、摘要接口使用 Host 替身。另执行 `make -C tests/mqtt_event_guard run` 和 `python3 tests/gateway/test_cloud_contract.py` 核对主题分类、协议示例及字段。不会连接设备、平台或改写真实配置。不能替代真实 SUBACK、Flash、BLE 鉴权和重启验收。
- R-01 复用 `make -C tests/gateway run`，新增输出 `PASS R-01 UART read counts, short write, command handoff and runtime snapshot`。检查 5 次非空短读、空轮询、切换时旧前缀与新数据的计数。转发短写后在释放 UART 锁的时点让第二线程读状态并直写，再核对 `uart.runtime` 的序号、长度、时间、编码及预览。驱动忙、失败和零写入均不得改写最后一次成功记录。该用例控制线程交接顺序，真实中断和串口时序需另行验证。
- DP-07A 随 `make -C tests/gateway run` 执行。自定义 4096 B 与 TB 实时属性 600 B 各在首片后模拟 DATA 取消再订阅、断连后复用连接句柄。UART1 应完整，BLE 旧消息为 0 B，下一条 128 B 两端都正确。UART1 用例在读出 256 B、驱动余 344 B 时切换并追加 128 B，区分切到 MQTT、切回 BLE 和只修改其他来源。真实 ISR、串口线速、调度延迟和 BLE 到达仍需设备验证。
- R2 同一目标增加 `PASS UART 120 B short reads`。每个模拟节拍释放 120 B，最后补 16 B。在累计读取 960、1920、2880、4080 B 时调度消费者。原先逐次占槽会在最后一个长窗口拒收两次 120 B。新用例要求 4096 B 逐字节相同，MTU 256 下 32 次通知，无入口溢出及额外丢弃。另测节拍回绕、缓慢输入、空闲尾块、半块切路由和换订阅。此为构造的 Host 调度窗口，实际吞吐、首轮稳定性待真机核验。
- DP-07B 复用 `make -C tests/gateway run`。要求看到 `PASS DP-07B SDK stall` 和 `PASS DP-07B 300/1200/2400 baud`，并满足原有最终 PASS 与退出码判据。普通路径在管道让出执行权时模拟发送任务，阻塞用例用独立 pthread 暂停 SDK 入队，要求放行前 BLE→UART1 与 UART1→BLE 已完成。另查运行锁零等待、断线淘汰满包和短尾、失效通知、接收后异步失败与重复扇出。
- 串口模拟按 8N1 线速每次释放 256 B，分别向 300、1200、2400 波特率下发 4096 B。持续不给空间时验证 300 8E2 超时和恢复 115200 8N1 后的 2 秒下限。Host 使用虚拟时间，不能证明实际硬件支持对应波特率、FreeRTOS 调度或弱网下的真实锁保持时长。执行方保存完整日志、首次失败及重跑结果。
- DP-05A/B 的 `tests/gateway/test_tx.h` 随 `make -C tests/gateway run` 编译。自定义 MQTT→UART1 和 UART1→MQTT 各跑 10 轮 4096 B。下行同时检查 BLE，模拟 2048 B TX 环形缓冲逐步排空。上行模拟每包 32 B 开销，第 16 包遇到 4320 B 积压，虚拟时间跨 tick 回绕，1200 ms 后恢复。逐字节检查全部目标。
- 覆盖两端同时暂忙后不同恢复顺序、等待中 A→B→A、UART 短写、MQTT `-2` 与普通失败、会话切换、尾包超时和恢复。两个后端分别暂停定时发送，核对 256+224+120 B 仅入队三包、20+256+20 B 连续完整，两次相同的 224 B 输入都保留。模拟时间和 SDK 返回值只验证固件控制流，不能判定 ESP-MQTT 重投、实测延迟或现场重复来源。
- DP-06A 的 `tests/gateway/test_ble_tx.h` 和 `nimble_mock.h` 由同一网关目标编译。提取实际 GATT 通知分片、订阅变更和 CMD 回复函数，模拟 MSYS 分配、追加、通知返回值和缓冲释放。MTU 256 时在第 31、32 次通知分别注入一次资源不足，交替跑 30 轮 MQTT→BLE+UART1 的 4096 B 逐字节检查。UART1→BLE 分两批各 2048 B，连续 30 轮，模拟缓冲紧张时插入 300 B CMD 回复。
- 另测 MTU 23、两来源竞争、超时回绕、断链复用句柄、取消后重新订阅、A→B→A、已构造但未提交的通知失效。8192 B 过载场景刻意暂停消费者，校验已有 8 个 UART1 槽接收 2048 B、溢出 6144 B、管理回复可发和恢复后 128 B 标记一致。Host 不覆盖真实控制器、空口、命令写入端 GATT 状态或持续吞吐。标准输出保留逐项结果。
- 退出码为 0 且末行输出 `PASS DP-05 Host gateway integration` 才通过。标准输出给出队列峰值、字节计数和顺序。压力测试允许按预期拒收，恢复后不能混入旧字节。Host 无法证明实际链路、PUBACK、断电保持、物理串口或设备资源水位。
- 可选检查使用 `ASAN_OPTIONS=detect_leaks=0 UBSAN_OPTIONS=halt_on_error=1 make -C tests/gateway run BUILD=build/asan EXTRA_FLAGS="-fsanitize=address,undefined -no-pie"`，不包含泄漏检测。
