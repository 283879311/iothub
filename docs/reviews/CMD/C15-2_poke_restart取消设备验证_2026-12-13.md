# C15-2 poke-only restart 取消设备验证（2026-12-13）

> 文档状态：CURRENT（设备验证记录，限定时点）。
> 结果等级：`DEVICE_VERIFIED`（仅限 poke 取消判据）。
> 镜像：`1.3-a80193a1` / `build_sha 11f02d169`，BIN
> `6b31bc5556e923887baf3173c07355785bd9c285c83f34d662977046c7cbe332`。
> 基线：`main@d5626ef8` + 本分支补丁 `a80193a1`。
> 关联设计：[C15-2 poke-only restart 取消设计](../../design/CMD/C15-2_poke_restart取消设计_2026-12-13.md)；
> 原始观察记录在审查分支 `review/final-b1-clean-20261206 @ 99a8476b`（未合入 `main`）。

## 1. 目标

验证修正后的 poke latch 方案在真实恢复路径上：

1. netcheck poke 仍会触发；
2. MQTT 在 poke 后自行连上时，排队的 poke restart 被跳过；
3. 不再出现"连上后仍重建一次"的多余断连；
4. 配置变更（FORCED）路径不受影响（本设备轮未触发配置变更，见 §6 边界）。

## 2. 环境

| 项 | 值 |
|---|---|
| 设备 | `IotHub-65D8`（BLE/串口身份交叉核验） |
| 芯片 | ESP32-D0WD-V3 rev v3.0 / 4 MB |
| 串口 | `/dev/ttyUSB0`（CH340 `1a86:7523`） |
| 测试镜像 | `1.3-a80193a1` / `11f02d169` |
| 原始固件 | `1.3-087317a8-dirty` / `dabde5c16` |
| MQTT | `139.9.93.245:21883` |
| 目标 SSID | 用户指定 302（持久配置已为 302） |
| 刺激 | 单次 `network.tryconnect`（302 + 错误口令 + 唯一 idempotency_key） |

## 3. 执行时间线（串口单调时钟）

```text
 36512  rx network.tryconnect
 36532  operation accepted op-0733AF6A07B44501 ttl=45000
 52592  tryconnect failed: reason=15(4WAY_HANDSHAKE_TIMEOUT)
 57862  auto_connect: selected saved profile index=3（有 IP 无互联网）
 64162  GOT_IP（TQ2018）→ mqtt restart attempt (backoff step 1)
 75712  netcheck: fail_internet gen=3 stage=internet
 80852  auto_connect: selected saved profile index=0（302）
 87102  GOT_IP（302）
 91292  netcheck: mqtt not up after grace -> poke restart
 92102  mqtt restart attempt (backoff step 1)   ← 合并 ENSURE+poke 的 apply，启动客户端
 92392  netcheck: ok gen=5 stage=mqtt
 92722  MQTT connected
 93112  mqtt restart attempt (backoff step 1)
 93112  restart skipped: poke target already connected   ← 排队 poke 通知被跳过
```

关键对照：修复前同一场景在 MQTT 连上后仍执行一次 `restart attempt` 并断开约 1.1 s；
本次在 93112 ms 只打印 skip，未再重建，93112 ms 之后无 `MQTT_EVENT_DISCONNECTED`。

operation 终态（只读轮询）：

```text
state=failed  error=wrong_password
stages={wifi_connected:false, ip_acquired:false,
        internet_verified:false, mqtt_connected:false}
stages_source=snapshot
受理→终态 16.1 s（串口：36532 → 52592）
```

## 4. 判定

```text
POKE_TRIGGERED            = PASS（91292 ms）
SKIP_OBSERVED             = PASS（93112 ms）
POST_SKIP_REBUILD         = NONE
POST_SKIP_DISCONNECT      = NONE（93112 ms 之后 0 次）
MQTT_STAYED_CONNECTED     = PASS
OPERATION_TERMINAL        = PASS（failed/wrong_password，16.1 s）
RECOVERY_302              = PASS（302 GOT_IP 87102 → MQTT connected 92722，5.62 s；
                                       stimulus 36512 → MQTT 92722，56.21 s）
POST_CHECK_STABILITY      = PASS（5/5）
```

`SKIP_OBSERVED=NONE` 时本项应记 NOT_REPRODUCED 而非 FAIL；本次命中。
本结果只覆盖 poke 取消判据，不外推到配置变更重建、defer 或 hook 分支。

## 5. 恢复

- 停止串口采集，恢复原始 4 分区（bootloader/partition/otadata/app），esptool 校验通过；
- 整片回读 4,194,304 B 与原始备份逐 4 KB 块比较：

```text
差异块 3 个：0x9000 / 0xA000 / 0xB000（全部在 NVS）
FLASH_NON_NVS_RESTORE = PASS
NVS_CONFIG_CHANGE     = AUTHORIZED（302，保持）
NVS_SEMANTIC_DIFF     = NOT_INDEPENDENTLY_VERIFIED
```

- 恢复后串口 `1.3-087317a8-dirty` / `dabde5c16`，BLE 身份一致，302 上 5/5 稳定。

## 6. 边界

- 单设备、单镜像、单次刺激；不构成统计结论；
- 未触发配置变更（FORCED）路径的设备验证，未覆盖 defer/hook 分支；
- 构建通过 + 本次设备行为只证明该路径，不外推到其它网络/负载；
- C15-2 整体仍为 `PARTIAL`（attributes/hook 覆盖未变），CMD-15 保持 `TEST_PENDING`；
- 原始串口日志仅本地保留，已生成脱敏副本。

## 7. 证据

本地目录（未提交、未上传）：

```text
/home/tc/esp/workspace/iothub/.zcode/review/c15_poke_device_20261213/
  serial.log（原始）/ serial.redacted.log
  restore_boot.log（原始）/ restore_boot.redacted.log
  device_exec.json / device_exec.log
  flash.log / restore_write.log / readback.log
  readback.bin（含 NVS，仅本地）
  SHA256SUMS
```

构建证据：`.zcode/review/c15_poke_build_20261213/`（build_fix.log、镜像与哈希）。

GitHub 未返回该分支提交的 status checks；Host/构建 PASS 均按本地执行证据采信，
不表述为 GitHub Actions 通过。
