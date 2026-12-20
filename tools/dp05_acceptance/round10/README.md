# DP-07C 第十轮整合回归脚本（2026-12-20）

本目录为 DP-07C 本轮实际执行脚本留存；不含凭据、设备 MAC、局域网地址或 token。复用镜像 `1.3-c0c212ba-dirty / 9a7f2504c`，未重建/未重烧。

- 执行目录：`/tmp/dp07c-20261220`；证据目录 `/tmp/dp07c-20261220/evidence`；基线临时文件 `state/baseline.json`（本地生成，不入库）。
- `dp07a_lib.py`、`r3lib.py`、`serial_logger.py`、`reset_capture.py`：来自第九轮脚本归档 `29066530` 的适配副本，路径/输出改为本轮独立目录。
- `round10_baseline.py`、`dp07a_baseline.py`：只读核验设备/镜像/TB/共享属性/网络/UART/路由基线。
- `round10_stageA_sixdir.py`：Stage A 自定义 MQTT 六向 4096 B ×3（每轮 15 s 收齐 + 连续监视 1 s，记录通知长度/MQTT 边界/首差/摘要）。
- `round10_restore_verify.py`：首失败后恢复 TB 原连接、路由 2/5/2、UART 115200 及最终核验。
- `build_round10_bundle.py`：脱敏证据包与 SHA256SUMS。
- 结果：Stage A UART1→BLE 第 1 轮失败（4096 B，first_diff=360），按任务书首失败即停；Stage B–F 未执行（NOT_RUN）。原始证据见 `evidence/dp05-device-acceptance` 分支 `round10/`。
