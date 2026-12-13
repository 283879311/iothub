# C15-2 netcheck poke restart 观察（2026-12-13）

> 文档状态：CURRENT（观察记录，非缺陷结论）。
> 来源：C15-2 BUSY 诊断设备执行（[执行记录](C15-2_BUSY诊断设备执行_2026-12-13.md)）。
> 结论等级：`OBSERVED`。未定位根因，不归因 PR #7，不修改生产代码。

## 1. 现象

设备 65D8 / 诊断镜像 `1.3-d5626ef8`（`APP_C15_BUSY_DIAG=ON`）上，一次错误口令
`network.tryconnect` 失败并恢复 302 后，串口出现：

```text
183393  netcheck: mqtt not up after grace -> poke restart
184593  netcheck: ok gen=5 stage=mqtt
184953  MQTT connected
185293  mqtt restart attempt (backoff step 1)
186073  MQTT connected
```

时间关系：netcheck 在 MQTT 宽限期未看到连接，poke 了重启；MQTT 随后自行连上
（184.95 s），已排队的 restart 仍在 185.29 s 执行，造成一次约 1.1 s 的多余断连，
随后 186.07 s 重新连上。

```text
POKE_RESTART_AFTER_CONNECT   = OBSERVED
```

## 2. 影响

- 未导致 C15-2 operation 终态异常（终态在 144.8 s 已发布）；
- 未导致 STA 恢复失败；
- 造成一次约 1.1 s 的 MQTT 额外断连，未观察到 attributes/telemetry 丢失或 outbox 异常。

## 3. 已确认与未确认

已确认（串口）：

- poke 日志先于 MQTT 连接；
- MQTT 连接后仍执行了一次 restart attempt；
- restart 后 MQTT 自动重连成功。

未确认（不得推断）：

- poke 与 restart 执行之间的完整因果链（poke 标记 → defer/排队 → restart task 唤醒）；
- restart task 在执行前是否复核 `connected` 状态，或是否存在可取消条件；
- 该现象是否与 PR #7 的 restart/defer 修复相关；目前**没有证据**表明修复失效或回归；
- 该现象在正常网络/无 netcheck poke 条件下是否同样出现（本轮只出现一次）。

## 4. 后续（只读）

1. 源码只读追踪：`netcheck` poke 调用点 → `app_mqtt_schedule_restart()` →
   restart worker 的 defer/commit 检查 → 执行前状态复核；
2. 确认 restart task 是否有“已连接则跳过”的既有条件；若没有，仅记录为优化候选；
3. 不安排设备复测，不修改生产代码；如需设备验证，另行授权。

## 5. 边界

- 单次观察，不得外推为稳定复现或回归结论；
- 不改变 C15-2 PARTIAL、CMD-15 `TEST_PENDING`；
- 不涉及 P2、D-05 或 hook 目标实验。
