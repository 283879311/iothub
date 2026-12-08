# MQTT-EVENT-GUARD

> 文档状态：CURRENT。独立于 CMD-15 的 MQTT 稳定性改进项；不改变 C15-2 验收状态。

## 1. 范围

统一 MQTT `CONNECTED` / `ERROR` / `DISCONNECTED` 事件的当前客户端身份保护，并补齐
传输层错误分类与日志字段。Keepalive、重启退避和 `network.tryconnect` 的 `busy`
语义未改变。

## 2. 状态

| 项 | 状态 |
|---|---|
| implementation | `CURRENT`（软件实现完成） |
| host tests | `PASS`（`tests/mqtt_event_guard` 15/15） |
| clean firmware build | `PASS @ 24720047`（1209/1209，0 error，4 条既有 uart warning） |
| candidate sync | `PASS`（本地/远端 `ad7e5e38`） |
| remote CI coverage | `PENDING`（workflow 尚未加入 `mqtt_event_guard`） |
| device validation | `PENDING / NOT_RUN` |
| Keepalive / backoff | `UNCHANGED` |
| CMD-15 / C15-2 | 不因本项改变；仍 `TEST_PENDING` |
| 65D8 EOF root cause | `PENDING` |
| merge | `NOT_AUTHORIZED` |

## 3. 实现内容

- `CONNECTED`：只有 `event->client == s_mqtt.client` 才更新 connected/gen/last_error；
  过期客户端事件只记录并忽略。
- `ERROR`：同样做当前客户端判定；过期事件不更新 connected、fatal_error、last_error。
- `DISCONNECTED`：保留既有身份过滤；状态和 last_error 更新移入同一锁区。
- 新增 `main/mqtt_event.c/.h` 纯函数：
  - `app_mqtt_event_is_current()`
  - `app_mqtt_classify_error()`
  - `app_mqtt_error_class_name()`
- `MQTT_EVENT_ERROR` 新增记录：
  - `esp_tls_last_esp_err`
  - `esp_tls_stack_err`
  - `esp_tls_cert_verify_flags`
  - `esp_transport_sock_errno`
  - 当前 `connected_gen`
- `TCP_TRANSPORT + TLS=0 + sock_errno=0` 分类为
  `transport_closed_unspecified`，不写成 `broker_closed`。
- `last_error` 在事件处理路径内统一于 MQTT 锁内更新；保留短分类，不把完整字段串塞入
  96B 字段。

## 4. Host 验证

```text
make -C tests/mqtt_event_guard run
RESULT: PASS (0 failures)
15/15 cases PASS
```

覆盖当前/过期客户端身份判定、broker refused、TLS 三类字段、socket errno、
EOF 无附加字段、subscribe failed、other 和空 error handle。

## 5. 证据

```text
BUILD_COMMIT = 24720047c6e13c277b032d7b87fbb386fd421a86
BUILD_VERSION = 1.3-24720047
NINJA = 1209/1209
BUILD_ERRORS = 0
BUILD_WARNINGS = 4（既有 main/uart.c）
BIN_SHA256 = 8c7c9ca5d8ecf425e68e8cc325e690cb22893756eca86c46dc693e3eeced68af
ELF_SHA256 = 53f49faebabca5740be7fa4d13a24d69120ced223997fd170306583bfc03f45e
```

## 6. 边界

- 本项不证明真实 MQTT 回调时序、旧客户端事件到达顺序或 broker 行为；
  Host 只证明身份谓词和错误分类。
- `transport_closed_unspecified` 仍不能区分 broker 主动关闭、网络中间设备关闭或
  上游断链；需要真实环境证据。
- 本项未执行设备验证，未修改 Keepalive 或重启退避策略。
- 远端 CI 尚未加入 `tests/mqtt_event_guard`；需取得 workflow scope 后单独提交并确认实际执行 15/15。
- Host 15/15 只证明纯函数和模拟事件路径；不证明旧客户端事件在新 CONNECTED 之后到达时的真实 ESP-MQTT 回调时序。
- 65D8 的 `transport_read(): EOF` 根因仍未确定，不能把 `transport_closed_unspecified` 解释为 broker 主动关闭。
