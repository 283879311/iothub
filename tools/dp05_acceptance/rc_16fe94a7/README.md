# 正式候选 main@16fe94a7 RC 真机冒烟脚本

独立副本，基于 `tools/dp05_acceptance/round11`（commit `050d40ce`）适配：

- 候选 `main@16fe94a7fc81510d62463d9b3f4c4b6ea7826a4a`，版本 `1.3-16fe94a7`，`build_sha=1cb358125`。
- 全新工作目录 `/tmp/dp07c-rc-20261220`、输出目录 `evidence/`（不复用 round11 身份常量与旧输出）。
- 仅写应用分区 `0x10000`，不擦 NVS/不重刷 bootloader/分区表；测试允许的 MQTT 测试连接、路由位图与 UART1 波特率变更并在结束时恢复基线。

脚本：
- `rc_preflash_baseline.py`：旧镜像身份、配置与共享属性基线备份（本地原值不在证据包）。
- `rc_postflash_verify.py`：新镜像身份、NVS 保留配置、70 秒启动状态检查。
- `stageB_sixdir_rc.py`：六向 4096 B ×3；UART1→BLE 前两轮固定第十轮 R0/R1 载荷；原始字节/分段/尾部保存；单 UART 读线程。
- `stageC_concurrency_rc.py`：E01A 2/4/1 与 E01B 4/1/2 各 10 轮，每轮 3×600 B，管理查询每 5 轮 1 次；原始收发分段/尾部保存。
- `stageD_tb_uart_rc.py`：TB 路由/config/runtime 查询，UART1 115200→19200→115200，回复先于重启与回读一致，失败恢复基线。
- `stageE_observe_rc.py`：恢复后 600 s 观察（40 次 TB 遥测每 15 s、10 次 BLE 状态每 60 s、串口重置/断链扫描、最终独立回读；BLE 状态前刷新登录以覆盖 600 s token TTL）。
- `build_rc_bundle.py`：脱敏打包 `rc_16fe94a7/` 证据与递归 SHA256SUMS。

`env.sh` 与原始 `state/baseline.json` 仅在本地创建（mode 600），不得提交或上传。
