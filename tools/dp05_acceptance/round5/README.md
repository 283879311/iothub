# DP-05 第五轮 DP-06B 真机验收脚本（2026-12-20）

本目录为 DP-06B 真机验收使用的脚本原样留存，供审计与复跑参考；不含凭据、设备 MAC、局域网地址或 token。

- 执行目录为本地临时目录 `/tmp/dp06b-r5`；证据路径 `/tmp/dp06b-r5/evidence`；凭据由环境变量注入。依赖 `tools/dp05_acceptance/dp05lib.py`（Round4 已增加 `data_log` 通知明细记录）。
- `r5_a03_verify.py`：烧录后身份/配置核验。
- `r5_long_session.py`：DP-06B 单一 BLE 物理连接 30 分钟验收（60s 静默、1–11min 64B/s UART→BLE 无 GATT 命令、11–30min 每 60s 身份查询 + 4096B 样本/并发管理命令、1800s 后最终校验、主机主动断开、独立 post-session 复核）。
- `r5_param_probe.py`：主机连接参数探测（包含 BlueZ 设备缓存清除后的复核）。
- `r5_long_session_run2.py`：同一长期脚本的 Run2 输出命名版本（45/420 初始参数复验）。
- `final_verify_r5.py`、`build_r5_bundle.py`、`finalize_r5.py`、`reset_capture.py`：最终恢复核验与脱敏证据生成。
- 原始证据与摘要见 `evidence/dp05-device-acceptance` 分支 `round5/`。本轮发现主机初始参数 50ms/0/6000ms 与第二轮 45ms/0/420ms 不同，已在证据 `round5/phase_r5_environment_override.md` 单列。
