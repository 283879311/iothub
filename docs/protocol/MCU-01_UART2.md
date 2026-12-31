# MCU-01 · UART2 外部单片机指令接口

CURRENT · 1.3.4 候选 · 2026-12-31

## 连接

UART0 保留控制台，UART1 保留原网关。UART2 用于一问一答，不接入原始数据路由和回环，不参与 UART1 的 MQTT 独占判断。没有新增 NVS 配置、定时轮询或后台收发任务。外部芯片缺席不影响启动确认。

| ESP32 | 方向 | STC89C52RC |
|---|---|---|
| GPIO25 TX | → | P3.0 RXD |
| GPIO26 RX | ← | P3.1 TXD |
| GND | 共地 | GND |

实板先确认 GPIO25、26 空闲，断电接线。两端 9600 8N1，无流控。ESP32 是 3.3 V 逻辑，若 STC 板为 5 V，使用适合推挽 UART 的电平转换，禁止把 5 V TX 直接接到 ESP32。排除板载下载器与另一发送端并联驱动。参考 [STC 引脚资料](https://stcmicro.com/datasheet/STC89C52RC_Features.pdf) 和 [Espressif GPIO FAQ](https://docs.espressif.com/projects/esp-faq/en/latest/hardware-related/hardware-design.html)。

## 使用方法

BLE CMD 沿用已登录会话，在下列 params 对象顶层附带有效 token。自定义 MQTT 直接使用 params 对象。ThingsBoard 双向 RPC 使用完整外层对象。平台方法名与内层 cmd 一致，平台请求号、业务 id 和串口 seq 分别关联各自的请求。以下操作仅在获授权的测试台执行。

### 1. 只查本机驱动和计数

```json
{"method":"uart2.status","params":{"id":101,"version":"1.0","cmd":"uart2.status","args":{}}}
```

冷启动尚未交换时 driver_installed=false、seq=0、peer_status=-1。此命令不占用引脚、不探测外部 MCU。安装状态只表示驱动已经创建。最近一次成功应答才能证明当时通信正常。

### 2. 测试二进制回显

```json
{"method":"uart2.exchange","params":{"id":102,"version":"1.0","cmd":"uart2.exchange","args":{"op":1,"hex":"00A55AFF"}}}
```

示例响应中的 seq 和 elapsed_ms 以现场为准。

```json
{"id":102,"ok":true,"data":{"seq":1,"op":1,"hex":"00A55AFF","bytes":4,"elapsed_ms":27}}
```

### 3. 查询参考程序协议版本

```json
{"method":"uart2.exchange","params":{"id":103,"version":"1.0","cmd":"uart2.exchange","args":{"op":2}}}
```

参考程序回传 0100，表示协议 1.0。业务操作码由外部 MCU 实现，ESP32 不自行执行对应 IO。op 取 1–127 整数，hex 省略或为空表示零字节，最多 32 字节，十六进制字符成对连续排列。不接受额外参数。

## 线格式

| 顺序 | 请求 | 应答 |
|---|---|---|
| 0–1 | A5 5A | 5A A5 |
| 2–3 | seq，低字节在前，从 1 起，65535 后回到 1 | 原样回显 |
| 4 | op | 原样回显 |
| 5 | N = 数据长度，0–32 | M = 1 + 数据长度，1–33 |
| 从 6 开始 | N 字节数据 | 1 字节状态，后接 M−1 字节数据 |
| 最后 1 字节 | CRC-8 | CRC-8 |

CRC-8 多项式 0x07，初值 0，高位先行，不反射，结果不异或。覆盖从序号低字节至末个数据字节，包含 op 和长度，不含帧头和 CRC。应答状态 0 成功，1–255 由外部 MCU 定义为拒绝原因。例中 seq 为 1 时的两帧如下。

```text
请求  A5 5A 01 00 01 04 00 A5 5A FF 40
应答  5A A5 01 00 01 05 00 00 A5 5A FF DE
```

首次合法 exchange 才安装 UART2，分别使用 256 B RX 环形缓冲和硬件 TX FIFO。每次发送前清空旧输入。多路请求互斥，发送至多一次。等待应答占用当前命令调用线程，250 ms 从提交 FIFO 前开始，驱动读一次至多等一个节拍。初始化、外层传输与任务调度耗时另计。支持分次接收，忽略回显、旧序号、错误操作码和非目标数据。完整应答通过 CRC 后再判状态。外部设备应在收到请求后尽快应答，不主动推送。

| 错误码 | 操作 |
|---|---|
| uart2_busy | 正有交换或查询在进行，本次未发送 |
| uart2_io | 驱动安装、收发异常或短写，检查资源与线路 |
| uart2_timeout | 截止前没有匹配应答，先查外部设备实际状态 |
| uart2_crc | 收到匹配的坏校验帧，截止前没有正确应答 |
| uart2_rejected | 外部芯片明确拒绝，立即查询 status 的 peer_status |

status 提供自启动累计值。sent 统计完整放入 FIFO 的请求，replies 统计状态为 0 的应答，crc_errors 统计匹配的坏校验帧，同一次交换可先遇到坏帧再成功。timeouts、rejected、io_errors 分别统计未收到有效帧且未见匹配坏校验、对端拒绝、驱动错误。last_error 和 peer_status 对应最近一次进入串口执行的交换，下一次可能覆盖。查询、参数错误和忙拒绝不改变这些计数。传输超时、断线、短写和回包失败均可能发生在对端已执行之后。禁止自动重发有副作用的指令，业务 id 不提供去重。

## STC 端接入

参考实现见 [mcu01_peer.c](../../examples/stc89c52rc/mcu01_peer.c) 和 [mcu01_peer.h](../../examples/stc89c52rc/mcu01_peer.h)。接入已有 51 工程，按实际晶振和机器周期初始化串口，提供按顺序发送一个字节的 mcu01_putchar。主循环按序调用 mcu01_feed，帧间隔超过 50 ms 且存在残帧时调用 mcu01_reset。不要在串口接收中断里阻塞发送整帧。参考程序只实现回显和版本，其他操作回状态 1。不包含 STC 芯片启动代码、ISP、供电切换或烧录功能。

## 升级与退回

1. 按独立授权先保存原分配及配置。确认 C8E4 仍运行 1.3.3 / 2a251bedc，ota_0 valid。通过 ThingsBoard 后台 OTA 页面上传标题 iothub-esp32、版本 1.3.4 的文件型应用包。核对大小和 SHA-256 后只分配给该设备。小程序不增加升级入口。
2. 在最新遥测与历史记录中核对同一请求的 ota_progress、ota_rx_bytes、ota_elapsed_s、ota_speed_bps。1.3.3 是接收端，每 5% 分档，平台可能漏掉个别中间样本。校验完成 100% 后另核对 UPDATED、current、1.3.4 构建标识和 ota_1 valid。复核 Wi-Fi、MQTT、BLE 名称、UART1 参数与路由。
3. 先查 UART2 状态，再在已确认接线和单片机程序的测试台执行回显及版本查询。复核 UART1 数据未串入 UART2。意外重启、目标不符或应答异常时停止，保留遥测和错误码。故障回滚另行验证。
4. 接口为 v1 加法扩展。旧客户端不调用新命令即可继续使用。旧固件收到新命令预期 unknown_command。退回 1.3.3 无需迁移数据，失去 UART2 指令能力。退回操作需单独授权。
