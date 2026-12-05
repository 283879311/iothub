# Contract v1 快照清单

> **C1_CONTRACT_FILES = COMMITTED**
> **SNAPSHOT_RECORD = PENDING_C2_COMMIT**
> **CONTRACT_FREEZE = NO**

## 1. 基线

| 项 | 值 |
|---|---|
| 固件行为基线 | `1.3-1ff92db / build_sha 32b10dfa5 (2026-11-22)` |
| 固件源码提交 | `351c423c036aff4e20795f543b2176da7f0112b4` |
| `contract_version` | `1.1-draft` |
| 冻结状态 | 未冻结；待跨仓复核与双方签字 |

## 2. 四份文件（C1 提交树）

| 文件 | 工作区 SHA-256 | C1 blob SHA |
|---|---|---|
| `contract/v1/commands.json` | `2a51123822da670c21f48400e3e69053442ba6bca73c404e6564cb39a1477aad` | `5d0bbc4866f5a5534e26afd871fd11d7fbceaa98` |
| `contract/v1/errors.json` | `cbe3c67cecd8f21b4507855b32e8c4a15af46ca0f6592eae9258b3aa24320cce` | `c1051deee42ed08bcd6653d8d379d6a19fde9f13` |
| `contract/v1/states.json` | `c36b1d6eaa564b9d307396bf6d27c2fe2fc27dfef8abbbb5a916cf96dad08539` | `acbdb707a880be911be34f31fe78daf20472ec44` |
| `contract/v1/timing.json` | `b90379efe0d79e9e0722a9ea9456fbfa1a8596bf6c70b878e06bbed7239d107d` | `04ccebd122524b9fb0612e663d992c2b93295408` |

工作区与 C1 树的逐文件 blob 对应关系在 C2 修改前复核通过；若提交前 JSON 再变，必须重算。

## 3. C1 提交信息

| 项 | 值 |
|---|---|
| C1 commit SHA | `3647d8dbf00f49ae430c5528ec6659663c525f9b` |
| C1 修订链 | `a77f3ed` + `3647d8d`（以 `3647d8d` 树为准） |
| C1 提交日期 | 2026-12-05 |
| 说明 | 本文件不记录自身 C2 提交 SHA，避免自引用；C1 SHA 不得改写为评审分支 HEAD |

## 4. 冻结签字

| 角色 | 结论 | 日期 |
|---|---|---|
| 固件侧 | 待复核 | - |
| 客户端侧 | 待复核 | - |

## 5. 已知未决项

1. 原始 `0x00` 字节拒绝：已决策，待固件实现与验收；
2. `led.set`/`relay.set` 缺失 value 的回退语义：待确认；
3. `unsupported_version` 的 id 回显：BLE/MQTT 不一致，待确认；
4. `network.status.trial` 的 SSID：固件为 `ssid`，部分客户端/测试读 `trial_ssid`。

另：`config.set` 写请求幂等未实现（无 `idempotency_key`），属已登记限制，不是待决策项。

## 6. 冻结后动作

1. 客户端按本清单同步四份 JSON；
2. 重新生成 `data.js`，禁止手改；
3. 双方核对 JSON、`data.js`、README、测试入口与逐文件哈希；
4. 在双方签字后将 `contract_version` 提升/标记冻结，并把本文件状态改为 `FROZEN`。
