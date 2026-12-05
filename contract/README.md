# Contract 维护入口（v1）

> **状态：reconciled-draft（2026-12-05 修正）。四份 JSON 已按 `1.3-1ff92db` 行为基线整理；
> 未冻结，未经双方签字，不得据此宣称正式冻结。**

## 1. 权威文件

本目录 `v1/` 下四份 JSON 是协议事实的单一来源：

| 文件 | 内容 |
|---|---|
| `commands.json` | envelope、命令、参数、响应、错误、来源权限 |
| `errors.json` | 错误码、类别、客户端动作 |
| `states.json` | operation 状态机、终态、TTL |
| `timing.json` | 计时、容量、传输常量 |

协议说明 `docs/protocol/BLE命令协议规范.md` 是阅读入口，但字段级细节以 JSON 为准。
客户端仓 `contract/v1/` 是镜像；镜像不一致时以本目录已确认快照为准。

## 2. 当前基线

| 项 | 值 |
|---|---|
| `contract_version` | `1.1-draft` |
| `firmware_baseline` | `1.3-1ff92db / build_sha 32b10dfa5 (2026-11-22)` |
| `firmware_source_commit` | `351c423c036aff4e20795f543b2176da7f0112b4` |
| 说明 | `1ff92db` 是最后一次设备验证镜像；`351c423` 在其后设备行为无差异（`main/` 无 diff，另有 tests/tools 与文档/状态变更） |

历史基线 `1.3-9e1d6c5` 与 `1.3-2ef2a38` 只作为字段 `since` 和旧 wire 实录的出处，
不再作为四件套的统一 `firmware_baseline`。

## 3. 冻结流程

当前状态是 `reconciled-draft`，不是冻结版本。冻结必须按顺序完成：

1. 四份 JSON 内容对账（命令、错误、状态、计时与当前实现一致）；
2. 协议规范同步；
3. 提交整理结果；
4. 在**后续提交**中更新 `contract/SNAPSHOT.md`，记录整理提交 SHA 与四份文件 SHA-256；
5. 双方签字后，才可提升 `contract_version` 或标记 `frozen`。

**不要在同一提交的四份 JSON 内写入该提交自身的 SHA**：提交内容决定提交 SHA，会形成自引用。
快照提交 SHA 只放在 `contract/SNAPSHOT.md`、tag 或独立 manifest 中。

## 4. 更新流程

1. 先确认行为：源码、wire 实录或设备证据，三者分清；
2. 只在本目录改四份 JSON（单一事实源），并同步协议规范；
3. 提交后更新 `contract/SNAPSHOT.md`（提交 SHA + 逐文件 SHA-256）；
4. 客户端按已确认快照同步四份 JSON；
5. 客户端重新运行生成器产出 `data.js`，禁止手改生成文件；
6. 跨仓复核同一快照的 JSON、`data.js`、README 和测试入口。

## 5. 待决策项

以下行为尚未冻结，见 `commands.json#pending_decisions` 与 `#payload_rule_pending`：

1. **原始 `0x00` 字节**：已决策在 JSON 解析前拒绝，但 `1.3-1ff92db` 未实现；
   当前 wire 只保证拒绝有效 `\u0000` 转义。
2. **`led.set`/`relay.set` 缺失 value**：当前实现回退为翻转；是否为正式语义待确认。
3. **`unsupported_version` 的 id**：BLE 在 id 解析前返回、响应不含 id；MQTT 在 id
   可解析时回显 id；是否统一待确认。
4. **`network.status.trial` 的 SSID 字段**：固件实际字段是 `ssid`；部分客户端/测试
   读取 `trial_ssid`，跨仓同步时必须统一。

以下不是待决策项，而是当前实现的明确限制：

- **`config.set` 写请求幂等**：未实现 `idempotency_key`；重复提交会重新执行 patch，
  重试前先 `config.get` 读回确认。

## 6. 校验要求

- 四份 JSON 必须可解析，且 `contract_version`/`firmware_baseline`/
  `firmware_source_commit`/`status` 四件套一致；
- `command_sources` 必须覆盖 `commands` 的全部命令，不得多出；
- `possible_errors` 只允许真实 wire `error.code`；`possible_message_tokens` 的每个词
  必须按 `main/cmd_error.c` 的映射落入该命令的 `possible_errors`；
- `device.status.partition/stack` 的条件字段与源码一致；
- `errors.json` 必须覆盖实现中可返回的 wire code 与 message 诊断词；
- `timing.json#netcheck.verify_wait_ms` 必须与声明的 `firmware_source_commit`
  对应 `main/wifi.c` 的 `APP_NETCHECK_VERIFY_WAIT_MS` 一致（当前基线 `351c423`
  为 25000；后续 35s 修复不在本合同基线内，随新基线更新）；
- 客户端 `data.js` 必须由 JSON 派生，不得手改。
