# C15-2 小程序 network.status 消费者只读核查（2026-11-28）

> 文档状态：CURRENT（外部客户端只读核查记录，不构成协议决策或实施授权）。
> 客户端仓库：`/home/tc/WorkBuddy/2026-10-24-00-22-40/wx-ble-provision`。
> 范围：只读搜索 `network.status` 消费者、`mode`/`net_mode` 读取与缺失回退；未修改客户端、未运行构建/测试、未连接设备/TB。

## 1. 客户端基线

| 引用 | commit | 时间 | 说明 |
|---|---|---|---|
| 本机 `main` / HEAD | `aa4a9cf` | 2026-11-22 | 本机当前检出的 main |
| `github/main` | `5ffe17b` | 2026-11-23 23:18 | 远端 main 当前指向；含 `operation.get cleanup_state` 契约变更 |
| `bba65b5` | `bba65b5` | 2026-11-23 00:16 | **本机与远端实际存在**，是 `5ffe17b` 的祖先；此前“本机与远端均不存在”的表述已更正 |

## 2. `network.status` 消费者

### 2.1 `.mode` 读取

全仓仅 1 处读取 `network.status.mode`：

- `utils/acceptance.js:917`：
  ```js
  const st = cur0.st;   // protocol.networkStatus()
  ...
  mode: st.mode || '',
  ```
- 该值仅在 `utils/acceptance.js:965` 的诊断文案显示：`mode=` + `(snapshot.mode || '-')`。
- 无 `st.net_mode` 回退；`mode` 缺失时为空串，最终显示 `-`，不影响 T4 判定。

三个基线（`aa4a9cf`、`bba65b5`、`5ffe17b`）的 `utils/acceptance.js` 内容一致（SHA256 相同），均只读 `st.mode`。

### 2.2 `.net_mode` 读取

所有 `net_mode` 读取均来自 **`config.get().network`**，不是 `network.status`：

| 位置 | 来源 |
|---|---|
| `utils/acceptance.js:774/775` | `before.net` = `config.get().network` |
| `utils/acceptance.js:872` | `after.net` = `config.get().network` |
| `utils/acceptance.js:1070` | `cur.net` = `config.get().network` |
| `utils/acceptance.js:1559-1560/1572` | `data.network` = `config.get().network` |
| `utils/netdiag.js:367` | `net` = `config.get().network` |
| `pages/netcfg/netcfg.js:1046` | `cfg.network` |
| `pages/netcfg/netcfg.js:401` | `config.set` 的 `patch.net_mode` |

未发现 `network.status.net_mode` 的读取，也未发现 `st['mode']` / `st['net_mode']` 动态访问。

### 2.3 其他 `network.status` 字段

`sta_*`、`connected_ssid`、`internet_verified`、`cfg_state`、`mqtt_connected`、`mqtt_last_error`、`password_set`、`trial.ssid`、`last_disconnect`、`rssi/channel/bssid` 等被消费；`utils/netdiag.js`、`utils/provision.js`、`utils/bmirror.js`、`pages/netcfg` 均不依赖 `mode` 做判定。

## 3. 客户端 Contract 漂移

| 来源 | `network.status` 字段 |
|---|---|
| 固件实际 wire（`4e362b8`，`main/cmd.c:1239`） | `mode`；无 `bluetooth`；`trial={state,...}` |
| 客户端代码 `utils/acceptance.js:917` | `mode` |
| 客户端 Contract `contract/v1/commands.json`（三个基线） | 仍写 `net_mode`，并保留 `bluetooth` 对象；`trial` 无字段说明 |

客户端 Contract 在三个基线上均声明 `net_mode`：

- `aa4a9cf` / `bba65b5`：SHA256 `e2926c20817fd85b21a00ec8c63df901e5823f844db5ce34793e269a144d9148`
- `5ffe17b`：SHA256 `4680ea528ed5769b8c1022f0180d1e5f4e520029cf408c9ea6b9ac4833cb8d47`（差异为 `cleanup_state` 等，未改 `network.status` 字段）

因此：客户端**代码**按 `mode` 工作，客户端**Contract** 仍停留在 `net_mode`，固件当前只返回 `mode`。

## 4. 对 C 的影响

| 项 | 结论 |
|---|---|
| C 与当前客户端代码兼容 | **是**：代码只读 `mode`，双字段是加法式 |
| `mode` 缺失是否导致功能失败 | **否**：仅 T4 救援诊断文案显示 `-`，不影响 PASS/FAIL |
| 是否存在 `network.status.net_mode` 消费者 | **未发现** |
| 客户端 Contract 是否可作为权威 | **否**：`network.status` 仍写 `net_mode`/`bluetooth`，落后于代码与固件 |
| 是否可立即移除 `mode` | **不建议**：需先更新客户端 Contract 与 `acceptance.js:917` 或保留迁移窗口 |
| 客户端版本分布 | **UNKNOWN**：仓库无版本文件/tag/发布记录；仅三个可核对提交 |

## 5. 迁移建议

1. C（显式双字段 + 版本弃用）可保留为首选候选，但不冻结；
2. 双字段期间明确 `net_mode` 正式、`mode` 兼容，且同源派生、值一致；
3. 客户端只需改一处：`utils/acceptance.js:917` 优先读 `mode`，缺失时回退 `net_mode`（或按最终契约调整）；
4. 客户端 Contract 修正前，不能把任一 Contract 当作 `network.status` 的完整权威描述；
5. 版本分布 `UNKNOWN`，移除 `mode` 必须等明确发布/adoption 窗口；
6. B0 的 FAIL 保持原判，不因 C 兼容性追溯改判。

## 6. 证据

| 文件/引用 | SHA256 |
|---|---|
| `utils/acceptance.js`（`aa4a9cf`/`bba65b5`/`5ffe17b`） | `b1d083f98d78be3fb2ea4a75242916ac12fa31de1c53fd7245c2d92586eea62b` |
| 客户端 `contract/v1/commands.json`（`aa4a9cf`/`bba65b5`） | `e2926c20817fd85b21a00ec8c63df901e5823f844db5ce34793e269a144d9148` |
| 客户端 `contract/v1/commands.json`（`5ffe17b`） | `4680ea528ed5769b8c1022f0180d1e5f4e520029cf408c9ea6b9ac4833cb8d47` |
| `github/main` tip | `5ffe17b9ca2fe0ef0287b33b05ceab6862e7e497` |
| `bba65b5` | `bba65b5f7d42c0847f60105854c0b806a0083a94`（`5ffe17b` 的祖先） |

## 7. 边界与状态

- 只读搜索；未修改客户端或固件文件，未提交、未运行构建/Host/mock/设备测试。
- 未连接 BLE/TB；未执行 B0–B4；B5/B6 未批准；未发送 `network.tryconnect`。
- 服务端状态不变：P11/P12 PASS；B0 FAIL；阶段 B STOP；C15-2 `NOT_COVERED`；CMD-15 `TEST_PENDING`；历史 BUSY 未解释。
- `main@49e3f33` 未变。
