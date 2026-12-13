# C15-2 poke-only restart 取消设计（2026-12-13）

> 文档状态：PENDING（设计评审未正式完成）。设计成熟度：DESIGN_CANDIDATE。
> 范围（2026-12-13 更新）：设计 + 纯 Host 模型测试 + 生产实现 + ESP-IDF 构建验证 +
> 指定设备路径验证。设计评审状态仍为 PENDING；实现与验证结果见 §5/§6，
> 设备验证只覆盖 POKE 取消路径，不代表设计整体已验收。
> 基线：`main@d5626ef8073e0587e6acb6cdaef6447da312f110`。
> 关联记录（在文档审查分支 `review/final-b1-clean-20261206 @ 99a8476b`，尚未合入 `main`）：
> `docs/reviews/CMD/C15-2_BUSY诊断设备执行_2026-12-13.md`、
> `docs/reviews/CMD/C15-2_netcheck_poke_restart观察_2026-12-13.md`。

## 1. 背景

设备执行 C15-2 时观察到：netcheck 在 MQTT 宽限期后 poke restart，MQTT 随后自行连上，
但已排队的 restart 仍在连接后 340 ms 执行，造成约 1.1 s 多余断连。

```text
183393  netcheck: mqtt not up after grace -> poke restart
184593  netcheck: ok gen=5 stage=mqtt
184953  MQTT connected
185293  mqtt restart attempt (backoff step 1)
186073  MQTT connected
```

该现象**不归因 PR #7**：PR #7 解决的是 restart 与 tryconnect 的 defer 原子交接；
本次是另一个问题——restart 意图已排队，但执行前不判断它是否已过时。

## 2. 源码事实（main@d5626ef8）

| 事实 | 位置/结论 |
|---|---|
| 宽限期与 poke | `netcheck.c:363-388`：4 s 宽限；仍未连接才 `app_mqtt_poke_restart()` |
| poke | `mqtt.c:2054-2062`：`s_restart_backoff_step = 0` 后 `app_mqtt_schedule_restart()` |
| 连接成功 | `mqtt.c:1470`：`s_restart_backoff_step = 0`（“连上即复位退避”） |
| 退避等待 | `mqtt.c:1930-1941`：`while (remain_ms > 0 && s_restart_backoff_step > 0)`，step=0 立即跳过等待 |
| commit 点 | `mqtt.c:2003-2010`：只检查 `s_restart_deferred`，然后 `s_restart_active=true` → `app_mqtt_apply_config()` |
| apply 入口 | `mqtt.c:1782-1800`：`app_mqtt_apply_config()` 会停止旧客户端并重建 |
| 强制重启调用点 | `config_apply.c:692`（MQTT 域）：`app_mqtt_clear_fatal()` + `app_mqtt_schedule_restart()` |
| 退避表 | `mqtt.c:1407-1419`：`{2000,5000,10000,20000,30000,...}` |

两个关键事实：

1. `s_restart_backoff_step = 0` 是**双重语义**：既是“连接成功复位”，也是“poke 立即推进”。
   worker 无法区分，CONNECTED 本身也会释放等待中的 worker。
2. commit 点只做 defer 判定，**不检查 `s_mqtt.connected` 或请求来源**。

附注：`mqtt.c` worker 附近注释仍写 `200ms/1s/2s/4s/8s/16s/30s`，与退避表
`2/5/10/20/30 s` 不一致，属注释漂移，建议在实现补丁中一并校正（不影响本设计）。

## 3. 设计目标与非目标

目标：

- netcheck poke 触发的 restart，在 commit 前 MQTT 已连接时**跳过**；
- 配置变更（MQTT 域）触发的重建**永不被跳过**；
- 不改变现有 defer/active 互斥与 pending 交接语义。

非目标：

- 不取消 GOT_IP / STA_DISCONNECTED 触发的 ENSURE 重启（保守保留）；
- 不引入“已连接就全局跳过”的规则；
- 不在本轮修改生产代码或安排设备复测。

## 4. 设计

### 4.1 重启意图

```c
typedef enum {
    APP_MQTT_RESTART_INTENT_NONE = 0,
    APP_MQTT_RESTART_INTENT_POKE,     /* netcheck：已连接则可取消 */
    APP_MQTT_RESTART_INTENT_ENSURE,   /* GOT_IP / DISCONNECTED / defer_end / boot */
    APP_MQTT_RESTART_INTENT_FORCED,   /* config_apply MQTT 域：永不可取消 */
} app_mqtt_restart_intent_t;

static app_mqtt_restart_intent_t s_restart_intent;          /* 待处理请求 */
static app_mqtt_restart_intent_t s_restart_pending_intent;  /* defer 期间合并 */
static bool s_restart_poke_queued;           /* poke 通知仍在队列 */
static bool s_restart_pending_poke_queued;   /* defer 期间合并 */
```

全部字段由既有 `app_mqtt_lock` 保护，不新增锁。

### 4.2 接口

```c
bool app_mqtt_schedule_restart(void);          /* 语义不变：ENSURE */
bool app_mqtt_schedule_restart_forced(void);   /* 新增：FORCED，供 config_apply MQTT 域 */
void app_mqtt_poke_restart(void);              /* POKE */
```

- `schedule(intent, poke_queued)` 锁内执行 `s_restart_intent = max(...)`，
  `poke_queued=true` 时置 `s_restart_poke_queued`；
- deferred 时同时合并 `s_restart_pending_intent` 与 `s_restart_pending_poke_queued`；
- 其余单飞创建/注册逻辑不变（PR #6/#7 语义保留）。

### 4.3 commit 点

在现有 defer 检查同一临界区内追加：

```c
app_mqtt_lock();
if (s_restart_deferred) {
    s_restart_pending = true;
    s_restart_pending_intent = max(s_restart_pending_intent, s_restart_intent);
    if (s_restart_poke_queued) {
        s_restart_pending_poke_queued = true;
    }
    app_mqtt_unlock();
    ESP_LOGI(TAG, "restart attempt deferred at commit/merged");
    continue;
}
if (s_mqtt.connected && s_restart_poke_queued &&
    s_restart_intent < INTENT_ENSURE) {
    s_restart_backoff_step = 0;
    app_mqtt_unlock();
    ESP_LOGI(TAG, "restart skipped: poke target already connected");
    continue;
}
s_restart_intent = INTENT_NONE;
s_restart_active = true;
app_mqtt_unlock();
```

为什么需要独立 poke latch（设计曾回退过一次）：

设备实测序列是 GOT_IP 先排 ENSURE、netcheck 后 poke，两者在同一个 worker
通知队列中合并。若只用单一 intent 取 max，首次 commit 以 ENSURE apply 后
会把 intent 清零，排队的 poke 通知随后以 `intent=NONE` 回落成第二次 apply，
多余断连仍然存在。因此 poke 必须由独立 latch 记录：

- `s_restart_poke_queued`：poke 置位，直到 worker 退出；
- commit 跳过条件 = `connected && poke_queued && intent < ENSURE`；
- apply 只清 `intent`，不清 latch，使排队中的 poke 通知仍能识别并跳过；
- ENSURE/FORCED 请求优先（`intent >= ENSURE` 不跳过）；
- 断链后 `connected=false`，下一次 commit 自然进入 apply。

其余要点：

- `s_mqtt.connected` 在 `MQTT_EVENT_CONNECTED` 中同样由 `app_mqtt_lock` 保护，
  判定与 active 声明在同一临界区，无新竞态；
- 判定到 `apply_config()` 之间仍有极小窗口（微秒级），目标是把确定性的
  秒级多余断连收敛掉，不宣称完全消除。

### 4.4 defer 交接

`app_mqtt_defer_end()` 目前用 `app_mqtt_schedule_restart()` 重调度。
设计改为用 `(s_restart_pending_intent, s_restart_pending_poke_queued)` 重调度：

- 仅 poke 被 defer 合并 → 恢复 POKE + latch，defer 结束后已连接则仍可跳过；
- 配置变更被 defer 合并 → 保留 FORCED，defer 结束后必定重建；
- 两类请求同时被合并 → intent 取 max（FORCED 胜出），latch 一并恢复，
  先按 FORCED 重建，排队中的 poke 通知随后跳过。

`app_mqtt_defer_timeout()` 与 `app_mqtt_defer_end()` 口径一致：消费
`pending_intent`/`pending_poke_queued` 后重调度并清零，避免超时路径遗留旧状态。

### 4.5 语义矩阵

| 请求 | 已连接 | defer | 结果 |
|---|---|---|---|
| POKE | 否 | 否 | apply |
| POKE | 是 | 否 | skip（意图保留） |
| ENSURE | 是 | 否 | apply |
| FORCED | 是 | 否 | apply |
| POKE→FORCED | 是 | 否 | apply |
| POKE→ENSURE | 是 | 否 | apply |
| POKE | — | 是 | defer pending(POKE) |
| FORCED | — | 是 | defer pending(FORCED) |
| POKE（defer 结束后） | 是 | 否 | skip |
| FORCED（defer 结束后） | 是 | 否 | apply |

## 5. Host 模型测试

测试文件：`tests/mqtt_restart_guard/test_poke_cancel_guard.c`（独立 pthread 模型，test-only）。
原 `test_mqtt_restart_guard.c` 保持不变（避免单文件超过 600 行）；
`Makefile` 的 `run` 目标同时运行两个模型与既有 source guard。

本轮已加入并通过（`make -C tests/mqtt_restart_guard run`：新模型 0 failures、
原模型 0 failures、source guard 0 failures）：

| 用例 | 断言组 | 结果 |
|---|---|---|
| POKE + 已连接 | `POKE_SKIP_*`（不 apply、skip 计数、step 归零、意图保留） | PASS |
| POKE + 未连接 | `POKE_OFFLINE_*`（apply、意图清零） | PASS |
| FORCED + 已连接 | `FORCED_CONNECTED_*`（apply、不 skip） | PASS |
| ENSURE + 已连接 | `ENSURE_CONNECTED_*`（apply） | PASS |
| POKE→FORCED / POKE→ENSURE | `ESCALATE_*`（apply） | PASS |
| POKE skip 后断链 | `POKE_DOWN_*`（skip 后断链再 commit → apply） | PASS |
| 两次 POKE 合并 | `POKE_COALESCE_*`（两次 skip、0 apply） | PASS |
| POKE + defer 交接 | `DEFER_POKE_*`（pending 不丢、按 POKE 重调度、结束后已连接则 skip） | PASS |
| FORCED + defer 交接 | `DEFER_FORCED_*`（pending 保留 FORCED、结束后 apply） | PASS |
| POKE+FORCED 同时 defer | `DEFER_MERGE_*`（取 max，FORCED 胜出） | PASS |
| ENSURE 与 POKE 合并后排队通知 | `MERGED_*`（首次 ENSURE apply，排队的 poke 通知 skip，apply 仅一次） | PASS |
| 并发 FORCED vs commit | `RACE_FORCED_*`（FORCED 不丢，最终恰好一次 apply） | PASS |

`MERGED_*` 是本轮设备实测序列的回归用例：GOT_IP 的 ENSURE 与 netcheck poke
在 worker 通知队列中合并，单一 intent 取 max 会在首次 apply 后丢失 poke 身份，
导致排队的 poke 通知回落成第二次 apply；poke latch 修正后该用例通过。

模型覆盖的是设计协议，不证明生产代码行为；实现在同一分支落地时已补 source guard
断言（commit 顺序、poke latch、forced 调用点、pending_intent/pending_poke 重调度、
defer timeout 路径），共 29 项并随 `make -C tests/mqtt_restart_guard run` 一起通过。
源级断言只证明结构，不替代 ESP-IDF 构建与设备验证。

## 6. 实现与验证（2026-12-13 更新）

已实现（分支 `feat/c15-poke-restart-cancel-20261213`）：

1. `main/mqtt.c`：意图字段 + poke latch、`schedule_restart_intent(intent, poke_queued)`
   内部入口、commit 跳过、两处 defer 合并意图与 latch、`defer_end`/`defer_timeout`
   按 pending 状态重调度、任务退出清理；
2. `main/mqtt.h`：新增 `app_mqtt_schedule_restart_forced()`；
3. `main/config_apply.c`：MQTT 域改调 forced；
4. `tests/mqtt_restart_guard/test_source_guard.py`：新增 17 项源级断言
   （意图合并、poke latch、commit 顺序、skip 位置、forced 调用点、defer 重调度）；
5. 退避注释按实际表 `2/5/10/20/30 s` 校正。

验证状态：

```text
Host 模型（原）           PASS
Host 模型（poke-cancel）  PASS（含 MERGED_* 回归用例）
source guard              PASS（29 项）
ESP-IDF 构建              PASS（1.3-a80193a1 / 11f02d169）
设备验证                  PASS（poke 跳过、无额外断连；见设备验证记录）
```

设备验证记录：[C15-2 poke-only restart 取消设备验证](../../reviews/CMD/C15-2_poke_restart取消设备验证_2026-12-13.md)。

## 7. 风险与限制

- commit 判定与 apply 之间仍有微秒级窗口，不是严格无锁证明；
- ENSURE 保持不可取消，poke 被 defer 合并且随后有 ENSURE 请求时会保守重建；
- poke latch 在 worker 生命周期内保持置位，只影响"已连接且无 ENSURE/FORCED
  请求"的 commit（重复/陈旧的 poke 通知），断链或任何 ENSURE/FORCED 都会放行；
- 若 worker 长期不退出，latch 长期为真；这只会抑制裸 `intent=NONE` 的
  重复通知 apply，不改变有请求时的行为；
- 模型测试不覆盖真实任务通知计数与 ACK gate 时序，设备行为需另行验证。

## 8. 边界

- 本文不修改源码、Contract、CMake 或设备；
- 不改变 C15-2 `PARTIAL`、CMD-15 `TEST_PENDING`、D-05 冻结状态；
- 不涉及 P2、hook 目标实验或 attributes 采集方式。
