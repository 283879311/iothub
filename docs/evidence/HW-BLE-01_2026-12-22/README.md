# HW-BLE-01 脱敏统计摘要与证据边界（2026-12-22）

本目录保存 HW-BLE-01 主动断链及广播恢复稳定性测试的脱敏统计摘要，完整报告见 [HW-BLE-01 验收报告](../../reports/HW-BLE-01_主动断链及广播恢复稳定性验收_2026-12-22.md)。

## 归档内容

- `stats.json`：30 轮稳定性、耗时分布、取证字段计数、前置复位说明和最终配置保持核验。

## 本地原始证据（不提交、不推送）

原始证据保留在本机执行目录 `/tmp/hwble01-20261222/`，包含串口原始日志、客户端事件、逐轮 JSON 和结果摘要；其中含完整设备地址、SSID、STA IP、BSSID 等未脱敏信息。下表仅记录文件名、大小和 SHA-256 以便本机核对，不包含原文：

| 文件 | 大小 (B) | SHA-256 |
|---|---:|---|
| `serial.log` | 105783 | `289a48f61cdf1c62b5ad3651b87ab0365b6e5ece63bba0d63d64b9369867673c` |
| `client_events.jsonl` | 33213 | `792a962a3d322eaef43bac97fbc2dd3395fc814a3468404b036a0f15b3eba63e` |
| `rounds.jsonl` | 151049 | `0cec0f8e3e279748c041dd0ca962985d7161783aecee54fff51294e89585f56e` |
| `result_summary.json` | 257932 | `1fd9e5146bb8e65d2938de86293567c0214e5d170e13058ca1a6b5b6c156df3b` |
| `run_stdout.log` | 65231 | `3db9d57ede27ff2092b7ae925f17c6fca6fe58e7f8c6cd0c9171872ad33209fb` |
| `REPORT.md` | 5195 | `a881893883405f01768404da616a92b3085c8856038b778ad0e771eabee379cf` |

`attempts/attempt1/`、`attempts/attempt2/` 为前两次 harness 脚本自身错误中止记录（未进入 30 轮），同为本机原始证据，不归档到仓库。

## 设备与基线

- 设备：`IotHub-C8E4`；固件：`1.3-24485527-dirty` / `build_sha 741022d8d`（未重烧、未改配置）。
- 最终恢复基线：数据路由 saved/effective=`2/5/1`，loopback=false，mqtt_exclusive=false；UART `9600 8N1`；网络正式配置在线、MQTT connected；trial=idle。
- 串口采集首次打开触发一次 CP2102 `POWERON_RESET`（发生在测试轮之前）；30 轮测试内无重启。
