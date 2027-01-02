# iothub

基于 ESP-IDF 6.0.x、面向经典 ESP32（4 MB Flash、无 PSRAM）的物联网控制与现场数据网关。当前产品以 **BLE NUS 本地管理 + ThingsBoard MQTT 远程管理/上报 + UART1 工业数据接入** 为核心；控制命令与原始字节数据分属两个平面。

> 当前源码核对基线见[固件 1.3 文档维护基线](docs/baseline/固件1.3文档基线_2026-11-18.md)；该文件是完整源码 SHA 的唯一维护位置。每轮执行前仍须核对实际 `main` HEAD 与源码差异。开发固件版本由构建时 Git 描述串生成：`1.3-<git短SHA>[-dirty]`；无 Git 元数据时为 `1.3-unknown`。

## 当前产品边界

[M1-12 MQTT 条件保存](docs/protocol/M1-12.md) 说明如何识别 Token 修改、处理冲突以及兼容旧固件。

[WIFI-02 小程序适配说明](docs/protocol/WIFI-02.md) 包含仅验证 Wi-Fi 的 BLE 能力识别、请求示例、主备网络回读和 ThingsBoard 客户端属性。

| 能力 | 当前状态 |
|---|---|
| 本地管理 | **BLE NUS Peripheral**，CMD 特征负责设备命令；Wi-Fi/MQTT 不可用时仍可现场管理 |
| 远程管理 | ThingsBoard MQTT RPC，使用与 BLE 相同的 v1 命令封装，并受命令来源策略限制 |
| 工业数据接入 | UART1、BLE NUS Data 特征、MQTT 数据主题，通过 `data_pipe` 转发原始字节 |
| Wi-Fi | 当前运行路径以 STA 为准；BLE 是首次配网、重新配置和断网救援入口 |
| OTA | ThingsBoard MQTT 版本上报、目标识别、分块接收及 SHA-256 核对。双槽启动确认及回滚机制保留。备用槽写入和启动切换须显式构建启用。 |
| Web / HTTP | **已从当前产品构建和运行路径移除**：无 Web 管理页、HTTP API、captive portal 或 Web OTA |
| Classic Bluetooth / SPP | **已移除**：不再构建、不再作为数据或控制通道 |
| MCP / JSON-RPC Server | 10 月的 1.2 方案曾讨论 MCP 兼容；当前固件没有实现 MCP Server，也不使用 JSON-RPC 2.0 |

Web/HTTP 与 Classic Bluetooth/SPP 的移除是面向有限 RAM/heap 的产品取舍，不是等待启用的功能开关。当前不要再按旧版规划把 Web 或 SPP 当作后续待办通道。

## 功能与命令

- **统一命令层**：BLE 和 MQTT 通过 `cmd_context`、来源策略与统一分发入口执行设备命令；底层 Wi-Fi、配置、GPIO、UART、operation 等模块仍各自拥有业务状态和资源。
- **设备与状态读取**：`device.info`、`device.status`、`network.status`、`gpio.status`、`uart.runtime`。
- **配置管理**：`config.get`、`config.set`；读取按 domain 过滤并脱敏。写入走配置应用/事务路径，不由 BLE 或 MQTT 传输代码直接写 NVS。
- **GPIO 控制**：`io.get`、`io.set`、`led.set/toggle`、`relay.set/toggle`。触摸输入事件复用同一设备控制逻辑；引脚默认值来自 Kconfig。
- **网络管理**：`network.status`、`network.scan`、`network.profile.list/delete/tryconnect`、`network.reconnect`、`network.tryconnect/apply/cancel`、`operation.get`。扫描、profile 管理和手动重连为 BLE 本地管理能力；MQTT 的 tryconnect/apply/cancel 受 `APP_CMD_MQTT_NET_TXN_ENABLE` 控制。当前源码头文件默认值为 `1`，因此默认策略允许 MQTT 网络事务，但只能操作 MQTT 自身拥有的 operation；实际镜像仍须核对编译宏/构建变体及设备回归证据。
- **三通道路由** 支持上位机通过 BLE CMD 或 MQTT RPC 设置 UART1、BLE 和 MQTT 的转发方向。路由单独修改无需重启。用 `config.get` 显式查询 `datapipe` 可对照保存值、生效值、回环和独占状态。
- **UART2** 提供独立的外部 MCU 指令通道。BLE CMD 和 MQTT RPC 可调用 [uart2.status 与 uart2.exchange](docs/protocol/MCU-01_UART2.md)。首次交换才初始化 GPIO25 TX 和 GPIO26 RX，固定 9600 8N1。UART1 路由与设备 OTA 流程不变。
- **UART1** 支持通过 BLE CMD 和 MQTT RPC 设置波特率、数据位、校验位和停止位。参数改变并保存后整机重启。`config.get` 读取保存值，`uart.runtime.active` 读取驱动值。工业数据由单一 RX 任务读取，命令直写 `uart.send` 仅限 BLE 并遵守路由独占规则。
- **链路诊断**：`data.loopback` 用于 BLE 数据通道诊断，不是 MQTT 远程控制功能。
- **恢复出厂**：BOOT(GPIO0) 长按触发本地恢复流程；现场恢复能力不依赖 Web 门户。

### 外部命令协议

BLE CMD 与 ThingsBoard MQTT RPC 使用项目自己的 v1 JSON envelope：

```json
{
  "id": "request-id",
  "version": "1.0",
  "cmd": "device.status",
  "args": {}
}
```

- 命令使用 v1。ThingsBoard 双向 RPC 可将完整 v1 请求放在对象 `params` 内，外层 `method` 与 `params.cmd` 必须相同。详见 [MQTT 协议适配](docs/architecture/MQTT_架构与验收总览.md)第 4.3 节。BLE 与自定义 MQTT 仍直接发送 v1。旧 v0 调用保持拒绝。
- `id` 用于请求/响应关联；成功结果与错误按当前 v1 命令协议返回。
- `auth.login` 仅用于 BLE 本地会话；登录 token 是应用层鉴权，不等同于 BLE 链路加密。
- MQTT 传输使用 ThingsBoard RPC topic（`v1/devices/me/rpc/request/+`）或自定义后端 topic。MQTT 可执行哪些命令由固件的 v1 命令表和来源策略共同决定，不应把“MQTT 已连接”理解为拥有 BLE 全部权限。

## 软件架构

控制面与数据面相互独立。控制面解释命令语义；数据面只搬运原始字节，不把工业设备帧送进 JSON 命令解析器。

```text
                    控制面
  BLE NUS CMD RX/TX                 ThingsBoard MQTT RPC
   6E400004 / 005                   v1/devices/me/rpc/*
          |                                |
          +---------------+----------------+
                          |
                 command context
              source / auth / policy
                          |
                  v1 command dispatch
                          |
         +----------------+------------------+
         |                |                  |
     config / NVS      Wi-Fi / operation   GPIO / UART
     config_apply      netcheck / owner    device state


                    数据面
    UART1              BLE NUS Data          MQTT data plane
  UART driver          6E400002 / 003        TB: telemetry / shared attrs
       |                    |                custom: iothub/<MAC>/data/*
       +--------------------+-----------------------+
                            |
                         data_pipe
             framing / routing / bounded queue
```

- **BLE**：固件仅以 NimBLE Peripheral 运行，提供 NUS 服务；Data RX/TX 使用 `6E400002/003`，CMD RX/TX 使用 `6E400004/005`。手机/PC 作为 Central 连接设备；固件不包含 Central/GATTC 客户端及 A/B peer 测试代码。
- **启动顺序**：加载配置和 operation 基础设施后先启动 BLE，再启动 Wi-Fi；因此 Wi-Fi 启动/连接故障不应阻断现场 BLE 救援。
- **Wi-Fi 事务**：`network.tryconnect` 由异步 operation 执行，按 owner、trial、operation ID 和 cleanup 生命周期管理；不会把“STA 已关联”直接当作提交成功。
- **联网验证**：DEF-NET-001 在候选拿到 IP 后验证 Broker TCP 路径和 MQTT 会话。当前 `got_ip` 是试连流程的联网验证就绪阶段，不只是 Wi-Fi 关联或 DHCP 成功；验证失败会进入失败清理/恢复路径。历史设备验收证据见 [R-NET 设备验收报告](docs/archive/2026-11/R-NET设备验收报告_2026-11-07.md)，不得外推为当前设备状态。
- **配置面**：配置结构、Wi-Fi profile、配置应用和事务 guard 分层管理；传输层不得绕过 `config_apply` 直接改写配置。
- **数据面**：UART1、BLE Data 和 MQTT 作为三个数据端口，由 `data_pipe` 按 NVS 路由配置转发。队列有界；队列满时允许丢帧并记录统计，不能把它描述为无损传输。MQTT 数据面发布使用 QoS 1 和 outbox 入队机制；这不代表设备侧所有前置队列都绝不丢帧。
- **资源约束**：默认构建针对 4 MB Flash、无 PSRAM 的 ESP32。任务栈、队列、JSON 缓冲、MQTT outbox、BLE host/GATT 和 largest free block 都是需要持续审查的资源；不要为了加功能重新引入已移除的 Web/AP 门户或 SPP 常驻负担。

## 网络与 ThingsBoard

物联随控 M1-11 开发联调可单独启用 `CONFIG_APP_TB_DEVICE_BINDING`。登录蓝牙并更换出厂密码后，手机通过 `cloud.bind_device` 领取 ThingsBoard 设备 Token。见 [BLE 协议](docs/protocol/BLE命令协议规范.md)。仅限可信隔离环境。

- ThingsBoard 后端使用标准遥测、attributes 和 RPC topic；自定义 MQTT 后端使用项目自定义 topic。
- MQTT 设备 client ID 由 STA MAC 派生。
- **ThingsBoard** 上行使用 `v1/devices/me/telemetry`，载荷为 `{"data":"<Base64>"}`。下行只处理 `v1/devices/me/attributes` 实时更新的顶层 `data`，Base64 解码后送入 `data_pipe`。重连不再补取离线值，初始快照和带 RETAIN 标记的旧属性不会转发。
- **自定义 MQTT** 通过 `iothub/<MAC>/data/up` 和 `iothub/<MAC>/data/down` 收发原始字节。两种后端的数据面均与 RPC 分离。三通道 Host 联调步骤见[测试入口](tests/README.md)。
- 周期遥测与低优先级 attributes 会在资源/ outbox 积压时让路；RPC 响应不经过低优先级状态合并路径。
- MQTT 网络事务命令受 `APP_CMD_MQTT_NET_TXN_ENABLE` 编译门禁控制；当前 `main/cmd_policy.h` 未被构建参数覆盖时默认值为 `1`。因此默认源码策略允许 MQTT 发起 tryconnect/apply/cancel，但 owner 校验仍限制其只能操作 MQTT 自身的 operation。若部署策略不允许云端换网，必须在目标构建中显式关闭该宏，并核验最终镜像构建变体；不得仅凭旧规划稿判断开关状态。

## OTA 与分区

固件仅对接 ThingsBoard 后台 OTA 分配，设备侧限定 MQTT。OTA-01 支持当前版本遥测、固件目标识别及元数据检查。默认按 OTA-02 每块请求 2048 B，只接收和校验。OTA-03 使用构建开关 APP_TB_OTA_INSTALL，启用后会写备用槽、回读并复核目标，成功则切换下次启动分区并安排重启。OTA-04 安装版在选槽前保存事务，重启后检查目标镜像、关键服务与 ThingsBoard 应答。确认后才报告 UPDATED，旧槽恢复后报告 FAILED 并抑制同包重装。已完成 [1.3.1 至 1.3.4 三轮单机升级](docs/reports/OTA-07_1.3.4_2026-12-31.md)。从 1.3.3 起接收固件时每跨过 5% 上报进度、累计字节、平均速率与耗时。异常回滚仍待实测。微信小程序没有升级入口。

使用 IOTHUB_RELEASE_VERSION 指定发布版本，开发构建默认保持原有命名。见 [ThingsBoard MQTT OTA 方案与检查步骤](docs/design/OTA/ThingsBoard_MQTT_OTA_2026-12-30.md)。

当前 `partitions.csv`：

| 分区 | Offset | Size |
|---|---:|---:|
| nvs | `0x9000` | 16 KiB |
| otadata | `0xD000` | 8 KiB |
| phy_init | `0xF000` | 4 KiB |
| ota_0 | `0x10000` | `0x1E0000` = 1.875 MiB |
| ota_1 | `0x1F0000` | `0x1E0000` = 1.875 MiB |
| storage | `0x3D0000` | `0x10000` = 64 KiB（当前无 Web/LittleFS 资源镜像） |
| coredump | `0x3E0000` | 32 KiB |

## 构建与烧录

推荐使用仓库构建入口。脚本优先使用环境变量 `IDF_PATH`，未设置时尝试从 `~/.espressif/v*/esp-idf` 定位 ESP-IDF，并显式配置工具链、Python venv 和 Ninja：

```bash
tools/idfbuild.sh              # 默认 NimBLE profile，执行 build
tools/idfbuild.sh flash        # 烧录（可附加 -p /dev/ttyUSB0 等 idf.py 参数）
tools/idfbuild.sh monitor
tools/idfbuild.sh paths        # 查看 ninja / cmake / toolchain / idf.py / python 定位
tools/idfbuild.sh cache-guard  # 检查/清理生成器不匹配的 build 缓存
tools/idfbuild.sh version      # 显示使用的 ESP-IDF 版本
```

当前根 `sdkconfig` 使用 NimBLE，且它是唯一的构建目标。原 Bluedroid 回退 profile 已于 2026-11-21 退役（`sdkconfig.bluedroid` 与对应实现已删除），不再作为受支持的构建路径。

等价原生命令（需自行激活 ESP-IDF 环境并确保 Ninja 在 PATH 中）：

```bash
idf.py set-target esp32
idf.py build
idf.py -p PORT flash monitor
```

GPIO 默认值由 `main/Kconfig.projbuild` 配置并写入 `sdkconfig`：继电器 GPIO16、状态灯 GPIO4、输入 GPIO27（默认启用触摸输入）。UART1 使用 TX GPIO17 / RX GPIO18。调整引脚前必须核对 ESP32 模组实际引脚能力、Flash/PSRAM 占用和板级电路；GPIO34–39 仅输入，不能配置为输出。

## 首次使用（BLE 本地管理）

1. 手机或主机扫描设备广播，连接配置的 BLE 设备名；当前固件为 NUS Peripheral。
2. 发现 NUS 服务并订阅 CMD TX `6E400005`，向 CMD RX `6E400004` 发送 v1 `auth.login`（`args.username/password`）；成功后 token 位于响应 `data.token`。首次使用请通过受控方式修改出厂管理凭据，不要把默认口令写入公共文档或日志。
3. 使用 `network.scan` 查看现场 AP，调用 `network.tryconnect` 创建异步 operation；通过 `operation.get` 查询阶段。联网验证就绪后，使用 `network.apply` 提交；需要中止时按 operation 状态调用 `network.cancel`。
4. 使用 `config.get` 读取允许的配置域，使用 `config.set` 并在 `args.patch` 中提交配置变更。密码/token 只返回是否已设置，不回显明文。
5. Wi-Fi 配置或 MQTT 配置变更后，分别确认 STA 网络、MQTT 会话和设备状态；不要把“配置已保存”误认为“远程连接已恢复”。

## 文档

文档按用途归类，完整入口见 [docs 文档导航](docs/README.md)。

- **架构**：[BLE](docs/architecture/BLE_架构与验收总览.md) · [CMD](docs/architecture/CMD共享命令架构与权限边界.md) · [MQTT](docs/architecture/MQTT_架构与验收总览.md) · [Wi-Fi](docs/architecture/WIFI-OP-RESOURCE-RACE_主文档.md) · [OTA](docs/architecture/OTA_架构与验收总览.md)
- **协议**：[BLE v1 命令协议](docs/protocol/BLE命令协议规范.md) · [微信小程序交互参考](docs/protocol/BLE微信小程序交互协议_T4_2026-10-24.md)
- **三通道网关** [设计与推进计划](docs/design/data-pipe-plan-20261219.md) · [十一轮真机验收报告](docs/reports/DP05_三通道数据网关真机功能验收报告_2026-12-19.md)
- **验证与待办**：[CMD 台账](docs/status/CMD任务台账.md) · [S6 现场验收状态](docs/status/S6现场验收总览.md)
- **设备报告**：[R-NET（历史）](docs/archive/2026-11/R-NET设备验收报告_2026-11-07.md) · [S6 阶段 A](docs/reports/S6阶段A回归结果_R1R2R3R5_2026-11-15.md)
- **文档基线**：[固件 1.3 文档基线](docs/baseline/固件1.3文档基线_2026-11-18.md)

## 已知限制与安全提示

- **BLE 当前未启用链路加密/绑定**；`auth.login` token 只是应用层鉴权，不能替代链路加密。部署时应限制物理接近范围，并在正式使用前更换出厂管理凭据。
- NVS 中 Wi-Fi/MQTT/管理凭据目前没有启用 NVS encryption；不得把可读取 NVS 的设备视为凭据保密。
- MQTT TLS 可按配置启用；使用明文 MQTT 时，网络路径上的凭据与命令缺少传输层机密性保护。
- SPP、Web/HTTP、captive portal 和 Web OTA 均不属于当前产品能力；不要依据旧版规划文档或残留常量推断这些功能仍可用。
- OTA-02 的 sha256_ok 只确认收到的内容与目标摘要一致。安装版的 boot_selected 只表示完成启动选择，仍需新镜像完成健康确认。
- 资源数值必须结合具体板型、固件 SHA、运行场景与日志记录；README 不给出跨构建通用的 heap 保证值。

## 测试凭据管理

测试设备 Token、Wi-Fi 密码、管理员口令、私钥和证书不得提交到公开仓库或 README。通过设备本地配置、受控环境变量或不纳入版本控制的文件管理；曾经公开过的凭据应视为已泄露并轮换。

Agent 与自动化协作规则见 [AGENTS.md](AGENTS.md)。
