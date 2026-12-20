# 正式候选 main@16fe94a7 RC 真机冒烟验收证据包（脱敏）

- 日期：2026-12-20
- 正式候选：`main` `16fe94a7fc81510d62463d9b3f4c4b6ea7826a4a`
- 设备：`IotHub-C8E4`
- 镜像：`1.3-16fe94a7` / `build_sha=1cb358125` / BIN `1,184,336 B` / SHA-256 `4e8ddc4f…`
- 授权方式：用户确认“授权执行”；仅写应用分区 `0x10000`，未擦 NVS、未重刷 bootloader/分区表，未修改 Wi-Fi。

## 结论：**正式候选 main@16fe94a7 RC 真机冒烟验收通过。**

| 阶段 | 结果 | 摘要 |
|---|---|---|
| A 刷写/身份/70s | **PASS** | 旧镜像 `9a7f2504c` 身份与配置备份确认；app-only 刷入候选并校验 hash；NVS 配置保留；新镜像身份 `1.3-16fe94a7/1cb358125`；70 秒启动/在线检查通过 |
| B 六向 4096 B ×3 | **PASS** | 18/18 逐字节一致共 73728 B；R0/R1 固定 SHA 一致；原始收发字节/分段/尾部保存；设备计数补充核对通过 |
| C E01A/B 并发 ×10 | **PASS** | E01A 10/10、E01B 10/10；各 18,000 B，合计 36,000 B；各 2 次管理查询正常；统计核对通过 |
| D TB 路由/串口改参 | **PASS** | TB 路由/config/runtime 查询；115200→19200 重启→115200 重启；两次回复先于重启；保存/active/回读一致 |
| E 恢复/600s 观察 | **PASS** | 40/40 TB 遥测、10/10 BLE 状态；无重启/断链；最终独立回读镜像/在线/UART/路由/属性/网络基线一致 |
| F10 断电保持 | NOT_COVERED | 未执行 |

## 证据结构
- `candidate_image_manifest.json`、`build_host/`：正式候选构建/镜像/Host 回归记录（来自 `main@16fe94a7`）
- `stageA/`：预刷基线、端口探测、app-only 刷写日志、70 秒启动与外设/NVS 保留核验
- `stageB/`、`stageC/`、`stageD/`、`stageE/`：逐轮原始分段/载荷对比、控制记录、串口重启段及最终观测（`attempts/` 保留脚本问题尝试）
- `serial/serial_events.txt`：连续串口关键事件摘录（脱敏）
- `SHA256SUMS`：递归文件摘要

## 备注
- 仅对授权字段做变更：MQTT 测试连接配置（Stage B 期间临时切换并恢复 TB）、路由位图、UART1 波特率/帧格式；未改 Wi-Fi、未擦 NVS、未写 bootloader/分区表/otadata。
- 原始凭据、SSID、STA IP、MAC、client_id、NVS 及固件二进制不在证据包内。
