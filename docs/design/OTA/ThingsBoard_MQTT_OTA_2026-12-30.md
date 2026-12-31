# Firmware 1.3 · ThingsBoard MQTT OTA

文档状态 CURRENT · 2026-12-30 · [进度与关闭条件](../../status/CMD任务台账.md)

## 产品范围

管理员只通过 ThingsBoard 后台 OTA 页面上传应用镜像并分配给设备或设备配置文件。设备仅通过已建立的 ThingsBoard MQTT 连接查询、上报和下载。自定义 MQTT、BLE、微信小程序均无升级入口，不增加命令、规则链、HTTP 下载、固件托管服务或小程序页面。保留 v1 命令、已有客户端属性和工业数据通路。

平台侧需要核实测试账号的固件管理权限、产品 Device Profile 和遥测保存路径。设备看到的是平台分配信息，单凭 MQTT 消息无法判定平台操作是否来自浏览器。后台角色授权和操作审计由平台控制。设备仅请求 ThingsBoard 原生固件内容，禁止按共享属性中的 URL 下载。

## OTA-01 的设备行为

1. 开发构建继续使用 Git 描述串。正式包单独设置 IOTHUB_RELEASE_VERSION，格式为三段十进制整数，各段不得有多余的前导零，最多 31 字节。正式包的 Version 与运行镜像中的版本完全相同。同一发布版本只对应一个镜像。保留 build_sha 追溯具体构建。
2. 在 ThingsBoard 的周期状态遥测中加入 current_fw_title 和 current_fw_version。原有客户端属性 fw_version 保留，表示当前版本。设备读取的目标 fw_version 来自共享属性，两处含义不同。
3. 收到属性响应主题的有效 SUBACK 后，请求一份独立的固件共享属性快照。与设备绑定查询共用编号分配器，分别保留各自待收请求编号。重连重新查询。实时通知若只含部分字段，只触发重读，不能拼装新旧目标。忽略 RETAIN、过期、重复和其他客户端的回复。初始快照不把 data 转发到串口或 BLE。
4. 对目标检查产品名、版本格式、备用槽实际容量、校验算法和摘要格式。仅认可 SHA256 或 SHA-256 加 64 位十六进制摘要。本步骤只检查元数据。实际摘要在 OTA-02 末尾核对。有效目标与当前版本只作相等比较，different 不代表已获准升级或降级。
5. 每次收到对应快照后单独向 v1/devices/me/telemetry 上报诊断。禁止上报虚假的 DOWNLOADING、VERIFIED 或 UPDATED。没有应答、请求或遥测入队失败时不能拿历史值当作当次成功。首版识别阶段依靠下一次变更或重连重新取数。

| 方向 | Topic | 用途 |
|---|---|---|
| 订阅 | v1/devices/me/attributes | 实时更新与重读触发 |
| 请求 | v1/devices/me/attributes/request/{id} | sharedKeys 只选 fw_title、fw_version、fw_size、fw_checksum、fw_checksum_algorithm、fw_url |
| 响应 | v1/devices/me/attributes/response/{id} | 仅接受本次 ID 对应的 shared 对象 |
| 上报 | v1/devices/me/telemetry | 当前版本和本次目标诊断 |

| ota_target_status | 含义 |
|---|---|
| unassigned | 空响应对象、空 shared 或没有固件字段 |
| current | 同产品、相同版本，元数据格式通过 |
| different | 同产品、版本不同，元数据格式通过 |
| wrong_product | 标题非 iothub-esp32 |
| external_url_unsupported | 存在有效值或格式异常的外部 URL 字段 |
| bad_size | 长度非正整数、超过备用分区或无可用备用槽 |
| bad_checksum_metadata | 算法或摘要格式不符合约定 |
| invalid_metadata | 响应结构错误或必需的版本或标题缺失 |

仅 current 和 different 返回 ota_target_version 与 ota_target_bytes 的目标值，其他情况清空版本并写 0，避免留下旧目标。三个 ota_target_* 为项目诊断遥测，独立于平台标准 fw_state。平台 OTA 页面可能仍显示 INITIATED。

## OTA-02 分块接收与 SHA-256

管理员在 [ThingsBoard 后台 OTA](https://thingsboard.io/docs/user-guide/ota-updates/) 为单台隔离设备分配文件型固件。设备只使用现有 ThingsBoard MQTT 会话。默认构建会产生实际下载流量，逐块更新摘要后丢弃数据。开启安装选项后的差异见 OTA-03 和 OTA-04。

| 方向 | Topic | 处理 |
|---|---|---|
| 订阅 | `v2/fw/response/+/chunk/+` | 接收二进制固件块或空结束块 |
| 订阅 | `v2/fw/error` | 当前传输结束，不回显原始错误载荷 |
| 请求 | `v2/fw/request/{id}/chunk/{index}` | 每次发送十进制文本 `2048`，QoS 1，不保留 |
| 上报 | `v1/devices/me/telemetry` | `ota_rx_status`、`ota_rx_bytes`、`ota_rx_request`，OTA-06 增加每 5% 的进度遥测，详见下文 |

1. 仅 different 进入候选流程。相同版本、空目标、URL 包或元数据错误均不发固件请求。版本只作相等比较，本阶段允许对其他版本做传输验证。确认实时属性、块响应、错误三个订阅的 SUBACK 后开始。独立快照查询也须先取得属性响应订阅授权。
2. 每次传输一个新 id，从块 0 开始。每次只等一个序号。SDK 分片重组后精确匹配主题，忽略保留消息、旧会话、重复和乱序块。每块长度必须等于剩余字节数与 2048 的较小值。最后一个数据块即便不足 2048 B，也要再请求空块。仅在空块、累计长度与 SHA-256 都符合预期时报告 sha256_ok。
3. 收到固件字段更新先暂停，20 秒内以最新完整快照为准。相同目标保留前缀，变更目标使用新 id 从头下载，空快照或非法元数据结束旧传输。过期响应不能启动下载。平台未通知撤销时，在下一次重连或快照更新时才能识别。
4. 遥测任务检查超时。每块达到 10 秒后，在下次检查时重发，最多重试 3 次。入队失败也计作一次尝试。正常检查周期约 10 秒，不承诺精确到秒。超时重发可能与回复交错，重复字节不会再次进入摘要。重新联网后未完成的传输从零开始，无跨连接前缀复用。
5. 已核对通过或收到平台错误的目标仅在本次启动 RAM 中记忆，重连收到相同快照时重报结果，避免循环下载。换包、已确认撤销后重新分配或重启可再次下载。平台错误主题无 id，只按当前接收中的任务归属处理。设备断连可能导致诊断尚未发出。

| ota_rx_status | 判读 |
|---|---|
| idle / receiving | 无可下载目标或正在接收 |
| sha256_ok | 该次接收的总长度及 SHA-256 均匹配，未安装 |
| subscription_failed / subscription_timeout | 订阅入队失败、授权拒绝或未按时收到确认 |
| metadata_timeout / chunk_timeout | 快照过期或块重试用尽 |
| early_end / chunk_size_error | 空结束块过早或块长度不符 |
| checksum_mismatch / hash_error | 整包摘要不同或 PSA 操作失败 |
| server_error | 收到平台错误，终止本次传输 |

按当前目标、请求号和最新时间联合判读。默认接收校验版不写平台标准 fw_state，后台可能保持 INITIATED。校验成功不证明镜像适配本板或能够启动。仅安装版完成 OTA-04 确认后才可能发布升级成功状态。

## OTA-03 备用槽安装

`APP_TB_OTA_INSTALL` 是 CMake 构建选项，默认 OFF。开启后，来自 ThingsBoard 后台的有效分配会自动触发安装。无新增 RPC、BLE、HTTP 或微信操作入口。使用独立构建目录，避免安装选项保留在 CMake 缓存中。

```sh
idf.py -B build-ota03-on -DIOTHUB_RELEASE_VERSION=1.3.0 -DAPP_TB_OTA_INSTALL=ON reconfigure
idf.py -B build-ota03-on build
```

本命令只做离线构建。首次部署须另行核对基础版和目标版均包含 OTA-04 且开启安装选项。必须启用 Bootloader 回滚，且实际部署前另核实板载 Bootloader 与分区表。标题为 iothub-esp32，BIN 内部工程名为 iothub。沿用版本不同即可接收的规则，允许分配不同的旧版本。版本相同不会安装。目标必须为独立的应用 BIN。

1. 先验证第一块的镜像头、首段长度、芯片、应用描述区、项目名和精确版本。确认下一槽是另一 OTA 应用槽，容量足够，启动槽与运行槽一致，运行镜像未处于待确认状态。空 otadata 首次串口引导允许没有当前状态记录。
2. 使用 OTA_WITH_SEQUENTIAL_WRITES 按需擦写，每块成功才推进进度。写入前验长度和偏移。中断或失败时释放仍有效的写句柄。esp_ota_end 即使失败也会消耗句柄，不二次 abort。SDK 语义见 [ESP-IDF 6.0.3 OTA](https://docs.espressif.com/projects/esp-idf/en/v6.0.3/esp32/api-reference/system/ota.html)。
3. 收到空块后先核对接收长度和 SHA-256。再执行 esp_ota_end，核对分区镜像长度、描述区及完整 BIN 的 Flash 回读 SHA-256。读回包含镜像末尾的附加摘要。
4. 上报 flash_verified，发起全新共享属性查询。只接受同一会话最新请求的有效回复。已通过产品、格式与容量校验的版本、字节数和哈希须匹配。若撤销、过期、断线或元数据非法，放弃选择。换包按新目标重新下载，禁止使用旧写入进度。
5. 再核对分区，在最后一次确认后调用 esp_ota_set_boot_partition。成功后仅安排一次延迟重启，boot_selected 表示下次启动槽已选择。平台通知与本地选槽没有分布式原子性，调用开始后的撤销无法保证阻止重启。未见诊断回包时须核对真实启动槽与运行镜像。选槽阶段不会上报 UPDATED。

| ota_rx_status | 处理 |
|---|---|
| short_header / bad_image_header / bad_app_desc / wrong_chip / wrong_project / wrong_version | 检查包类型、芯片、工程与版本 |
| slot_unavailable / begin_failed | 检查运行槽、启动槽、容量和运行镜像确认状态 |
| write_range / write_failed / write_incomplete / end_failed | 检查数据长度、写入和镜像校验 |
| image_length / read_desc_failed / flash_mismatch | 写入后读回失败，禁止切槽 |
| flash_verified / boot_selected | 已完成分区核对并等待再次确认 / 已选择启动槽并安排重启 |
| select_failed | SDK 拒绝选择，不安排重启，检查实际 otadata |

安装版在原 MQTT 回调内执行顺序写入和校验，不增加工作线程或整包缓存。Flash IO 期间不持有 MQTT 运行态锁，但回调占用可能影响 MQTT 指令延时。ThingsBoard MQTT 栈从非 TLS 4096 B 或 TLS 6144 B 调至 7168 B。真机需测最小剩余栈、空闲堆、整包回读时延、业务响应和断线恢复。中断可能留下部分备用镜像，下次从首块开始。

## OTA-04 重启确认、回滚和失败包抑制

仅在 APP_TB_OTA_INSTALL=ON 时启用。管理入口仍为 ThingsBoard 后台的 OTA 页面，进度和结果通过 v1/devices/me/telemetry 发布。无小程序入口。仅凭 OTA 元数据无法判断对端 BIN 是否包含 OTA-04，管理员要核对构建清单。基础固件与目标固件都要支持事务，降回旧代码或默认接收版将失去本流程保障。

### 安装版的状态

| 平台 fw_state | 触发点 |
|---|---|
| DOWNLOADING | 订阅就绪，接收器发起分块请求 |
| DOWNLOADED、VERIFIED | 收到终止块，完成流式摘要、镜像与 Flash 回读校验后顺序入队 |
| UPDATING | 事务落盘并成功选槽，安排重启 |
| UPDATED | 新槽经确认，且当前分配与原事务匹配，同时上报 current_fw_title 和 current_fw_version |
| FAILED | 接收、安装出错时附带错误短码。选槽失败或启动后未能确认目标且已回旧槽时，事务结果附 boot_not_confirmed |

进度消息采用 QoS 1，重启或掉线可能看不到全部中间状态。未分配、元数据无效或查询超时查看 ota_target_status 与 ota_rx_status，避免把无归属的错误写给其他包。首次确认前暂停周期遥测中的 current_fw_*。事务外的错误仅做当次上报。

### 选槽与重启

1. 复核分配后，在 NVS 的 iothub/tb_ota_v1 写入目标槽地址、版本、包长度、完整 BIN 的 SHA-256、镜像描述区 ELF 摘要及抑制位。写入、提交或读回出错时返回 intent_write_failed，不调用选槽或重启。下载过程中不逐块写 NVS。
2. 联网前加载记录。目标槽、运行版本和 ELF 摘要吻合且状态为 PENDING_VERIFY 时开始试运行。命中 VALID 可恢复确认后尚未交付的结果。选槽前掉电、选槽失败或自动回滚后仍在旧槽，均按目标未确认处理。无法读取事务时暂停该事务，不能推断成功。无记录时保留原有独立启动确认流程。
3. 试运行至少观察 15 秒，检查操作表、BLE、UART、数据管道和 MQTT 初始化结果，并要求本次 ThingsBoard 会话取得有匹配请求号的完整有效分配或明确未分配响应。断链、重新订阅和刷新分配均作废旧快照。只有 SDK 确认成功才能进入已确认状态，调用失败会在窗口内重试。120 秒仍未确认或确认任务创建失败时请求回滚。SDK 若返回且未重启，查看串口并停止验收，不标记已回滚。
4. 连接正常且当前包的版本、长度和 SHA-256 均匹配时，借助现有 MQTT 发布回执驱动结果上报。匹配响应丢失或终态 PUBACK 缺失时，可在后续发布事件中再次查询或重发，重试间隔约 30 秒。入队失败可在下一次回执时重试。确认后才删除成功记录，失败则保留抑制位。记录更新失败或回执丢失可能产生重复终态。PUBACK 只说明 MQTT 层确认，平台入库和页面状态另验。
5. 同一失败包跨重连、跨重启不重复安装。有效换包，或设备收到明确撤销后再分配，可重试。只在平台上快速撤销再重发、设备未见撤销快照时，原抑制仍可能生效。目标变化时不向新任务补发旧结果。选槽开始后的分配变更无法撤回正在执行的本地选槽。

## 开发与验收

离线构建示例使用 1.3.0 作为版本格式验证样例，不发布此版本。使用独立构建目录并在变更版本时显式重配。CMake 的版本参数保留在该目录的缓存，需要回到开发模式时传空值或使用新目录。

```sh
idf.py -B build-ota01 -DIOTHUB_RELEASE_VERSION=1.3.0 reconfigure
idf.py -B build-ota01 build
```

主机回归见 [测试入口](../../../tests/README.md)。默认关闭安装选项时不调用 esp_ota_begin、esp_ota_write、esp_ota_end 或 esp_ota_set_boot_partition。没有新增常驻任务、分块缓冲或 NVS 写入。

平台与设备操作需独立授权。以下步骤只适用于关闭安装选项的基线。首次实测仅选择隔离的单台设备，保存原分配、身份和在线基线，禁止直接向存量 Device Profile 下发。核对以下项目并保留时间窗、镜像摘要和脱敏结果。

- 启动后检查当前版本遥测，区分设备客户端属性和平台共享属性。
- 后台分配本地文件型 Firmware 包，Title 为 iothub-esp32，Version 与目标 BIN 一致，核对在最新遥测中显示 different 和准确大小。核对绑定仍可用，记录同一请求号下由块 0 到空块的序列，核对 sha256_ok 与 ota_rx_bytes。确认没有重启、槽位改变或历史串口数据回放。
- 重连后再次看到目标，撤销分配后核对最新快照。若平台未通知删除，重连后确认。按设备配置文件继承情况判断是否仍有目标。
- 恢复原分配，核对版本、设备连接、配置与基线。无法恢复、身份不符或意外重启时停止，不自动补写。

## OTA-05 单设备实测记录

2026-12-30，按执行方提供的 OTA-04A 报告，C8E4 由 1.3.1（278746008，ota_0）经 ThingsBoard 单设备分配，使用 MQTT 下载 1.3.2（e61da906e，ota_1）。从 DOWNLOADING 到 UPDATING 约 213 秒，重启后分区为 valid，平台为 UPDATED / current，fw_error 为空。串口观察至约 203 秒，未见再次重启。Wi-Fi、MQTT、绑定信息、UART 9600 8N1、BLE 广播名 IotHub-C8E4、数据转发及 io.get 读回正常。

本次分配由执行方经后台 API 完成。记录覆盖正常路径，未验证后台页面手工上传操作、中途断网断电或故障回滚。下载中旧版 ota_rx_bytes 长时间显示 0，未逐段上报。现场观察到约每秒 5 次 12 B 的实时共享数据，来源未确认。

## OTA-06 下载进度与判读

从 1.3.3 开始，由正在运行的接收端通过原 MQTT 连接向最新遥测写入以下字段。**1.3.2 下载 1.3.3 时仍执行旧接收逻辑。** 验证新进度需要先让 1.3.3 运行，再分配另一份版本不同的合格镜像。仅在后台使用文件型 Firmware 包，不增加小程序升级功能或自定义命令。

| 字段 | 含义 |
|---|---|
| ota_rx_status | receiving 表示接收中。idle 表示当前无待下载任务 |
| ota_rx_request | 本次启动内的传输请求号，结合启动时段、目标和时间判断 |
| ota_rx_bytes | 当前传输已接受的累计字节数。安装版须写入成功，校验版须通过分块检查并进入摘要 |
| ota_progress | 整数百分数，开始为 0，接收期间向下取 5 的倍数，最高 95。终止块和完整性校验通过后为 100，安装版还须完成镜像和 Flash 回读校验 |
| ota_elapsed_s | 从首次请求准备就绪到最近一次接受数据的整秒数。包含期间的等待与重试，结束块、后续校验和重启不计入 |
| ota_speed_bps | 累计平均速率，单位 bit/s。用累计字节数乘 8000 除以经过的毫秒数，向下取整，零毫秒时为 0 |

- 进度跨档才额外上报一次，短包可能跨过多档。接收状态变化另行上报，最终状态可重复携带 100。中间样本不重复触发 fw_state。进度遥测入队失败时继续请求下一块。不要假定平台原生 OTA 页面自动显示自定义字段，可在该设备最新遥测和历史记录中核对。
- 重发同一块不会重复计数。传输中断且重连后仍需下载时，以新请求从 0 开始。idle 和无接收字节的 metadata_timeout 只发状态，平台上保留的其他数值可能来自上一次传输。没有新增进度持久化或断点续传。
- 100 仅表示数据已校验。即使达到 100，目标复核、选槽或启动确认仍可能失败。按版本、分区 valid、UPDATED、current 与配置回读判定整次升级。
- 正常 shared data 转发的单条日志降为 DEBUG。通过 pipe 计数及目标端字节判断业务是否持续。保留错误与 OTA 状态日志。

### 单设备复验顺序

1. 先核对 C8E4 当前运行 1.3.2、ota_1 valid、目标 current、配置及业务基线。后台 OTA 页面上传 1.3.3 应用 BIN，核对标题、版本、大小与 SHA-256，仅分配给该设备。预期切换至 ota_0，重启确认并复查 BLE 名称、网络、MQTT、绑定、串口与路由。
2. 待 1.3.3 稳定后，另行安排不同版本的升级。检查同一请求的进度、累计字节、耗时与平均速率。传输完成时核对字节数等于包大小，另查最终状态及启动槽。
3. 断网、掉电、失败镜像回滚与同包抑制属于独立实机用例。未取得对应授权不制造故障。若身份、摘要、分区、目标不符或异常重启，停止追加分配，保留遥测与串口事件。
