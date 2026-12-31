# OTA 与启动回滚架构及验收边界

> **文档状态：CURRENT（当前 1.3 OTA 能力边界）**
> 当前范围包括启动回滚和 [ThingsBoard MQTT OTA 目标识别、分块接收与校验](../design/OTA/ThingsBoard_MQTT_OTA_2026-12-30.md)。默认只接收和校验。安装版的状态机见下文。

## 1. 当前已实现

- 分区表定义 `ota_0` / `ota_1` 两个 OTA app 槽。
- `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y` 启用 bootloader 镜像回滚机制。
- `app_ota_confirm_running_image()` 只对 `ESP_OTA_IMG_PENDING_VERIFY` 状态启动独立健康确认任务；常规启动或已确认镜像不重复执行。
- 无 ThingsBoard 事务时沿用原有判据。健康确认任务先等待至少 15 秒，再在最长 120 秒窗口内检查 STA 是否取得 IP 或 MQTT 是否已连接；满足任一条件即调用 `esp_ota_mark_app_valid_cancel_rollback()`。
- 窗口耗尽则调用 `esp_ota_mark_app_invalid_rollback_and_reboot()`；无事务时若确认任务创建失败，保持 PENDING_VERIFY，后续重启由 bootloader 处理。安装版试运行任务创建失败时立即请求回滚。
- 以上是启动后的镜像健康确认/回滚机制，不是固件下载或升级传输。
- OTA-01 在 ThingsBoard 上报当前版本，订阅共享属性并匹配独立查询的目标快照。仅解析元数据，未写入备用分区。
- OTA-02 由 main/ota_download.c 维护单包接收状态、超时、校验与终态。main/mqtt.c 仅负责 MQTT 订阅、收发、锁和超时调度。OTA-02 默认构建保留原启动确认条件。
- OTA-03 安装版在首块检查后用 main/ota_store.c 顺序写入非运行槽。接收完毕后校验镜像、读回字节并重新查询分配，只有目标仍相同才选择新分区，复用 app_reboot_schedule 安排重启。
- 写入、结束及切槽由 MQTT 回调串行执行，不持有 MQTT 运行态锁。接收期间旧槽继续运行。开始写入后备用槽原内容可能被破坏，ESP-IDF 也可能更新备用槽的 otadata 状态。放弃安装时不承诺恢复旧备用镜像。

### OTA-04 重启与结果归属

- main/ota_transaction.c 独占 iothub 命名空间中的 tb_ota_v1。选槽前写入、提交并读回。启动时在 Wi-Fi 和 MQTT 启动前恢复事务，核对槽地址、版本、ELF 摘要及 otadata 状态。
- main/main.c 记录关键模块启动结果。main/ota.c 复用确认任务，15 秒后才可确认，120 秒内未确认则请求回滚。事务存在时单独取得 IP 或 MQTT CONNECTED 均不满足条件。确认任务调用 SDK，MQTT 回调处理结果，不在 MQTT 锁内写 NVS。
- 平台当前分配与事务匹配时才报告终态。事务成功回执后删除记录，失败回执后保留对应包的抑制标记。完整撤销或有效换包解除抑制。细节见 [ThingsBoard MQTT OTA](../design/OTA/ThingsBoard_MQTT_OTA_2026-12-30.md)。

## 2. 实机覆盖与待验收项

- [单设备报告](../reports/OTA-07_1.3.4_2026-12-31.md) 记录从 1.3.1 到 1.3.4 三次正常升级和配置保持。OTA-06 对下载按 5% 分档，终止块和校验通过后上报 100。安装完成以新槽确认和 UPDATED 为准。
- 尚未实测意外掉电、断网重连、Bootloader 实际回滚或后台页面上传。无断点续传。1.3.3 下载 1.3.4 的进度遥测已实测。
- Bluedroid 回退构建 profile 已于 2026-11-21 退役，当前固件构建仅保留 NimBLE。
- 恢复出厂、首次启动、NVS 配置保持必须作为独立用例验证，不能由自动回滚代码存在推导为通过。

## 3. 验收与安全边界

1. “双 OTA 槽 + bootloader rollback + app 健康确认”只证明回滚基础设施已接入；不代表 OTA 升级功能已交付。
2. 每次扩大部署前需核对 ThingsBoard 消息控制面、固件数据面、镜像来源校验、分块完整性、断点/失败处理、分区容量和堆/栈预算。
3. 每次设备升级/烧录/回滚验证均需明确镜像 SHA、设备身份、目标槽、操作步骤和回滚判据，并获得独立授权。
4. 本文不授权下载固件、写 Flash、切换启动槽、重启设备或操作串口/BLE。

## 4. 当前状态入口

- CMD 与设备命令状态：[`CMD任务台账.md`](../status/CMD任务台账.md)。
- BLE 设备侧与 NimBLE 兼容性：[`BLE_架构与验收总览.md`](BLE_架构与验收总览.md)。
- MQTT 控制面与数据面：[`MQTT_架构与验收总览.md`](MQTT_架构与验收总览.md)。
- Wi-Fi 启动与 owner 事务边界：[`WIFI-OP-RESOURCE-RACE_主文档.md`](WIFI-OP-RESOURCE-RACE_主文档.md)。
- 项目文档导航：[`README.md`](../README.md)。