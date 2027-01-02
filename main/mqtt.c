#include <stdatomic.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "cJSON.h"
#include "driver/gpio.h"
#include "driver/uart.h"
#include "esp_check.h"
#include "esp_crt_bundle.h"
#include "esp_event.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "esp_ota_ops.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "mbedtls/base64.h"
#include "mqtt_client.h"

#include "cmd.h"
#include "cmd_error.h"
#include "cmd_net_adapter.h"
#include "cmd_policy.h"
#include "cmd_v1.h"
#include "common.h"
#include "config.h"
#include "config_cloud.h"
#include "config_apply.h"
#include "constants.h"
#include "data_pipe.h"
#include "mem_guard.h"
#include "mqtt.h"
#include "mqtt_event.h"
#include "mqtt_rx.h"
#include "ota.h"
#include "ota_tb.h"
#include "ota_transaction.h"
#include "ota_download.h"
#include "state.h"
#include "uart.h"
#include "wifi.h"

static const char *TAG = "mqtt";
#define MQTT_STOP_EVENT_TELEMETRY BIT0
#define MQTT_STOP_EVENT_BOOST     BIT1
#define MQTT_STOP_EVENT_RESTART   BIT2
#define MQTT_IO_EVENT             BIT3

extern app_config_t s_config;
mqtt_runtime_t s_mqtt = {0};
static volatile bool s_mqtt_connecting = false;

bool app_mqtt_connecting(void)
{
    return s_mqtt_connecting;
}

/* 配置变更入口清致命位:换 token/host 后允许重新尝试连接(1.3-43) */
void app_mqtt_clear_fatal(void)
{
    app_mqtt_lock();
    s_mqtt.fatal_error = false;
    app_mqtt_unlock();
}

/* 出站队列深度(监控/风暴观测用,未启动时为 0) */
static esp_mqtt_client_handle_t app_mqtt_client_safe(void);
static esp_mqtt_client_handle_t app_mqtt_client_acquire(void);
static void app_mqtt_client_release(void);

int app_mqtt_outbox_size(void)
{
    esp_mqtt_client_handle_t client = app_mqtt_client_acquire();
    int size = 0;

    if (client != NULL) {
        size = esp_mqtt_client_get_outbox_size(client);
        app_mqtt_client_release();
    }
    return size;
}

/* 1.3-89:低优先级 state/attributes 的有界让路。
 * outbox 积压时只延后可合并的状态，置 IO 事件表示"还有最新值待发"；
 * RPC 响应仍走各自的直接 publish，不经过此闸门。 */
#define APP_MQTT_LOW_PRIO_OUTBOX_LIMIT 2048
static uint32_t s_low_prio_outbox_defer;

static bool app_mqtt_low_prio_defer(void)
{
    int outbox = app_mqtt_outbox_size();

    if (outbox <= APP_MQTT_LOW_PRIO_OUTBOX_LIMIT) {
        return false;
    }
    s_low_prio_outbox_defer++;
    if (s_low_prio_outbox_defer <= 3u || (s_low_prio_outbox_defer % 20u) == 0u) {
        ESP_LOGW(TAG,
                 "low-prio publish deferred #%u (outbox): outbox=%d free=%u largest=%u",
                 (unsigned)s_low_prio_outbox_defer, outbox,
                 (unsigned)esp_get_free_heap_size(),
                 (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_DEFAULT));
    }
    return true;
}

/* 1.3-44:内存深紧张(CRITICAL)时被跳过的周期遥测拍数 —— diag 观测用 */
static uint32_t s_tele_shed_count;

uint32_t app_mqtt_tele_shed_count(void)
{
    return s_tele_shed_count;
}
static StaticSemaphore_t s_mqtt_lock_buf;
static StaticEventGroup_t s_mqtt_stop_events_buf;
static portMUX_TYPE s_mqtt_init_mux = portMUX_INITIALIZER_UNLOCKED;

_Static_assert(sizeof(esp_mqtt_client_handle_t) == sizeof(((mqtt_runtime_t *)0)->client),
               "esp_mqtt_client_handle_t must be same size as opaque client pointer");
_Static_assert(sizeof(TaskHandle_t) == sizeof(((mqtt_runtime_t *)0)->telemetry_task),
               "TaskHandle_t must be same size as telemetry_task pointer");
_Static_assert(sizeof(TaskHandle_t) == sizeof(((mqtt_runtime_t *)0)->boost_task),
               "TaskHandle_t must be same size as boost_task pointer");
_Static_assert(sizeof(TaskHandle_t) == sizeof(((mqtt_runtime_t *)0)->restart_task),
               "TaskHandle_t must be same size as restart_task pointer");

static void app_mqtt_ensure_runtime_init(void)
{
    app_mutex_ensure(&s_mqtt.lock, &s_mqtt_lock_buf, &s_mqtt_init_mux, true);
    app_event_group_ensure(&s_mqtt.stop_events, &s_mqtt_stop_events_buf, &s_mqtt_init_mux);
}

void app_mqtt_lock(void)
{
    app_mqtt_ensure_runtime_init();
    xSemaphoreTakeRecursive(s_mqtt.lock, portMAX_DELAY);
}

void app_mqtt_unlock(void)
{
    if (s_mqtt.lock != NULL) {
        xSemaphoreGiveRecursive(s_mqtt.lock);
    }
}

static esp_mqtt_client_handle_t app_mqtt_client_safe(void)
{
    esp_mqtt_client_handle_t h;
    app_mqtt_lock();
    h = s_mqtt.client;
    app_mqtt_unlock();
    return h;
}

/* 1.3-53:client 句柄的"借出/归还"协议 —— esp-mqtt 的 API 内部会取 MQTT_API_LOCK,
 * 而 mqtt_task 持该锁分发事件时会反向取 app_mqtt_lock,因此使用 client 期间不能
 * 持有 app_mqtt_lock(否则 ABBA 死锁)。改用引用计数:使用前借出、用毕归还;
 * restart 任务销毁旧 client 前等待借用清零。板上 coredump 实证:data_pipe 任务在
 * esp_mqtt_client_enqueue+64 解引用已被销毁的 client(LoadProhibited excvaddr=0x80)。 */
static int s_mqtt_client_users;

static esp_mqtt_client_handle_t app_mqtt_client_acquire(void)
{
    esp_mqtt_client_handle_t h;

    app_mqtt_lock();
    h = s_mqtt.client;
    if (h != NULL) {
        s_mqtt_client_users++;
    }
    app_mqtt_unlock();
    return h;
}

static void app_mqtt_client_release(void)
{
    app_mqtt_lock();
    if (s_mqtt_client_users > 0) {
        s_mqtt_client_users--;
    }
    app_mqtt_unlock();
}

static bool app_mqtt_connected_safe(void)
{
    bool ok;
    app_mqtt_lock();
    ok = s_mqtt.client != NULL && s_mqtt.connected;
    app_mqtt_unlock();
    return ok;
}

/* CMD-15 R1/R2：配置快照——在 C 内复制，锁外使用。
 * 覆盖 mqtt.c 当前实际读取的全部配置项；新增 s_config 读取点时必须同步扩展本结构。
 * 严禁把本结构的地址交给可能异步持有它的接口（esp-mqtt 用 s_token_snap 静态副本）。 */
typedef struct {
    uint32_t cloud_generation;
    char host[sizeof(((app_config_t *)0)->mqtt_host)];
    char token[sizeof(((app_config_t *)0)->mqtt_token)];
    char backend[sizeof(((app_config_t *)0)->mqtt_backend)];
    char sta_ssid[sizeof(((app_config_t *)0)->sta_ssid)];
    uint16_t port;
    uint32_t uart_baudrate;
    uint8_t use_tls;
    uint8_t net_mode;
    uint8_t bt_role;
    uint8_t uart_parity_mode;
    uint8_t uart_data_bits;
    uint8_t uart_stop_bits;
    uint8_t relay_power_policy;
    uint8_t led_power_policy;
} app_mqtt_cfg_snap_t;

static void app_mqtt_cfg_snapshot(app_mqtt_cfg_snap_t *snap)
{
    app_config_lock();
    snap->cloud_generation = app_cloud_generation_locked();
    app_copy_string(snap->host, sizeof(snap->host), s_config.mqtt_host);
    app_copy_string(snap->token, sizeof(snap->token), s_config.mqtt_token);
    app_copy_string(snap->backend, sizeof(snap->backend), s_config.mqtt_backend);
    app_copy_string(snap->sta_ssid, sizeof(snap->sta_ssid), s_config.sta_ssid);
    snap->port = s_config.mqtt_port;
    snap->uart_baudrate = s_config.uart_baudrate;
    snap->use_tls = s_config.mqtt_use_tls;
    snap->net_mode = s_config.net_mode;
    snap->bt_role = s_config.bt_role;
    snap->uart_parity_mode = s_config.uart_parity_mode;
    snap->uart_data_bits = s_config.uart_data_bits;
    snap->uart_stop_bits = s_config.uart_stop_bits;
    snap->relay_power_policy = s_config.relay_power_policy;
    snap->led_power_policy = s_config.led_power_policy;
    app_config_unlock();
}

/* 后端类型缓存：仅在 apply_config（C 内快照之后）更新；bool 读无撕裂。
 * 供 topic 选择等热路径使用，避免每次取 C。 */
static _Atomic bool s_backend_is_tb;

/* esp-mqtt 可能持有 credentials.username 指针（R5 未验证）。用模块静态副本：
 * 不把局部地址交给异步接口，也不指向会被 config.set memcpy 改写的 s_config.token。
 * 仅在 stop_clients 之后、client init 之前刷新。 */
static char s_token_snap[sizeof(((app_config_t *)0)->mqtt_token)];

/* CMD-15 R4：Wi-Fi 运行态快照——W 内只复制字段，锁外使用。
 * 与 config 快照是**先后两次独立快照**：各自字段受对应锁保护，
 * 但不保证 C 域与 W 域在同一时刻一致；禁止为联合快照引入 C→W 嵌套。 */
typedef struct {
    bool sta_has_ip;
    bool sta_connected;
    char connected_ssid[33];
    int connected_profile;
    uint32_t link_gen;
    const char *last_trigger;
    uint32_t last_gen;
    char sta_ip[16];
} app_mqtt_wifi_snap_t;

static void app_mqtt_wifi_snapshot(app_mqtt_wifi_snap_t *snap)
{
    app_wifi_runtime_lock();
    snap->sta_has_ip = s_wifi.sta_has_ip;
    snap->sta_connected = s_wifi.sta_connected;
    snap->link_gen = s_wifi.link_gen;
    snap->last_trigger = s_wifi.last_link.trigger;
    snap->last_gen = s_wifi.last_link.generation;
    snap->connected_profile = s_wifi.sta_connected ? s_wifi.connected_profile : -1;
    app_copy_string(snap->connected_ssid, sizeof(snap->connected_ssid),
                    s_wifi.sta_connected ? s_wifi.connected_ssid : "");
    app_copy_string(snap->sta_ip, sizeof(snap->sta_ip), s_wifi.sta_ip);
    app_wifi_runtime_unlock();
}

static void app_mqtt_build_uri(const app_mqtt_cfg_snap_t *cfg)
{
    snprintf(s_mqtt.uri, sizeof(s_mqtt.uri), "%s://%s:%u",
             cfg->use_tls ? "mqtts" : "mqtt",
             cfg->host,
             (unsigned)cfg->port);
}

static bool app_mqtt_is_thingsboard_backend(void)
{
    return atomic_load(&s_backend_is_tb);
}

static const char *app_mqtt_telemetry_topic(void)
{
    if (app_mqtt_is_thingsboard_backend()) {
        return "v1/devices/me/telemetry";
    }
    return "iothub/telemetry";
}

static const char *app_mqtt_rpc_topic(void)
{
    if (app_mqtt_is_thingsboard_backend()) {
        return APP_MQTT_TB_RPC_PREFIX "+";
    }
    return APP_MQTT_CUSTOM_RPC;
}

static const char *app_mqtt_attributes_topic(void)
{
    if (app_mqtt_is_thingsboard_backend()) {
        return "v1/devices/me/attributes";
    }
    return "iothub/attributes";
}

static int app_mqtt_publish_json(const char *topic, cJSON *root, bool is_telemetry)
{
    esp_mqtt_client_handle_t client;
    char *body;
    int msg_id = -1;

    if (root == NULL || topic == NULL) {
        return -1;
    }
    body = cJSON_PrintUnformatted(root);
    if (body == NULL) {
        ESP_LOGE(TAG, "cJSON_PrintUnformatted returned NULL");
        return -1;
    }
    client = app_mqtt_client_acquire();
    if (client == NULL) {
        cJSON_free(body);
        return -1;
    }
    /* 1.3-53:publish 期间不持 app_mqtt_lock(避免与 mqtt_task 事件分发的 ABBA),
     * 引用计数保证 client 不被并发销毁;计数更新单独在短锁内做 */
    msg_id = esp_mqtt_client_publish(client, topic, body, 0, 1, 0);
    app_mqtt_client_release();
    if (msg_id >= 0) {
        app_mqtt_lock();
        s_mqtt.last_msg_id = msg_id;
        if (is_telemetry) {
            s_mqtt.publish_count++;
        }
        app_mqtt_unlock();
        ESP_LOGD(TAG, "Published %s msg_id=%d len=%u count=%u",
                 is_telemetry ? "telemetry" : "attributes",
                 msg_id, (unsigned)strlen(body),
                 (unsigned)s_mqtt.publish_count);
    } else if (is_telemetry) {
        ESP_LOGW(TAG, "Publish telemetry FAILED, msg_id=%d", msg_id);
    }
    cJSON_free(body);
    return msg_id;
}

static void app_mqtt_add_common_active_online(cJSON *root)
{
    cJSON_AddBoolToObject(root, "active", true);
    cJSON_AddBoolToObject(root, "online", true);
}

static void app_mqtt_build_uart_frame_str(char *out, size_t out_size,
                                        const app_mqtt_cfg_snap_t *cfg)
{
    if (out == NULL || out_size == 0 || cfg == NULL) {
        return;
    }
    char frame[8];
    app_uart_build_frame(frame, sizeof(frame),
                         cfg->uart_data_bits,
                         (uart_parity_t)cfg->uart_parity_mode,
                         cfg->uart_stop_bits);
    app_copy_string(out, out_size, frame);
}

static void app_mqtt_build_client_id(void)
{
    uint8_t mac[6] = {0};
    esp_read_mac(mac, ESP_MAC_WIFI_STA);
    snprintf(s_mqtt.client_id, sizeof(s_mqtt.client_id),
             "iothub-%02X%02X%02X%02X%02X%02X",
             mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
}

/* ---------------------------------------------------------------------------
 * 1.3-07 数据面 MQTT 边:
 *   up   = iothub/{mac}/data/up    设备 → 云(纯字节,data_pipe 出站)
 *   down = iothub/{mac}/data/down  云 → 设备(入站直喂 data_pipe)
 * ThingsBoard 使用实时共享属性下行、遥测上行。
 * ------------------------------------------------------------------------- */
static char s_data_up_topic[64];
static char s_data_down_topic[64];
/* 方案 A(1.3-07,TB 原生化)的静态缓冲:base64 编码 + telemetry JSON + 下行解码
 * 入站由事件任务使用，出站由聚合发送方串行使用。 */
static char s_b64_buf[384];
static char s_telemetry_buf[512];
static uint8_t s_down_decode_buf[1024];

static void app_mqtt_build_data_topics(void)
{
    uint8_t mac[6] = {0};

    esp_read_mac(mac, ESP_MAC_WIFI_STA);
    snprintf(s_data_up_topic, sizeof(s_data_up_topic),
             "iothub/%02X%02X%02X%02X%02X%02X/data/up",
             mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
    snprintf(s_data_down_topic, sizeof(s_data_down_topic),
             "iothub/%02X%02X%02X%02X%02X%02X/data/down",
             mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
}

/* 管道任务不等待 MQTT 运行锁或 SDK 的 API 锁。端口注册前已初始化 M。 */
static bool app_mqtt_dp_try_online(bool *online)
{
    if (xSemaphoreTakeRecursive(s_mqtt.lock, 0) != pdTRUE) return false;
    *online = s_mqtt.client != NULL && s_mqtt.connected;
    app_mqtt_unlock();
    return true;
}

/* 只有 mqtt_dp_flush 调用 SDK。满包通知立即唤醒，短尾定时发送。 */
#define APP_MQTT_DP_AGG_BYTES        256
#define APP_MQTT_DP_OUTBOX_LIMIT     4096
#define APP_MQTT_DP_FLUSH_PERIOD_MS  250
/* 1.3-82:数据面必须用 QoS1 + store=true。
 * 官方 esp_mqtt_client_enqueue 对 QoS0 & store=false 不会入 outbox,而是把消息
 * 留在 connection.outbound_message 并返回 -1("not enqueued");原实现把它当异步发布,
 * 既误判成功又漏发。QoS1 会复制到 outbox,由 MQTT 任务发送并等 PUBACK;
 * 返回值是 message id(>0),不是 ESP_OK。 */
#define APP_MQTT_DP_QOS              1
#define APP_MQTT_DP_STORE            true

/* 一次写入最多拼出一个满包和一个短尾。满包结算前不接收下一块。 */
static uint8_t s_dp_agg[2 * APP_MQTT_DP_AGG_BYTES];
static TaskHandle_t s_dp_sender;
static size_t s_dp_agg_len;
_Static_assert(DATA_PIPE_CHUNK_MAX <= APP_MQTT_DP_AGG_BYTES, "one full packet per write");
static atomic_flag s_dp_owner = ATOMIC_FLAG_INIT;
static atomic_uint s_dp_session;
static atomic_uint s_dp_enqueued_bytes;  /* 原始数据累计值，区别于编码长度和 PUBACK */
static unsigned s_dp_agg_session;
static bool s_dp_retry;
static TickType_t s_dp_busy_since;
typedef enum { DP_SENT, DP_BUSY, DP_FAILED } dp_send_result_t;

/* pipe.tx 是本地受理字节，入 outbox 和受理后失败分别按原始字节计数。
 * 分类日志每 8 次一次，PUBACK 同步输出累计值，不能当作对端收妥证明。 */
static uint32_t s_dp_drop_outbox_bytes;
static uint32_t s_dp_drop_enqueue_bytes;
static uint32_t s_dp_drop_encode_bytes;
static uint32_t s_dp_drop_notconn_bytes;
static atomic_uint s_dp_flush_fail_bytes;
static uint32_t s_dp_drop_events;

static void app_mqtt_dp_note_drop(const char *reason, size_t bytes, int outbox, int rc)
{
    if (strcmp(reason, "outbox") == 0) {
        s_dp_drop_outbox_bytes += (uint32_t)bytes;
    } else if (strcmp(reason, "enqueue") == 0) {
        s_dp_drop_enqueue_bytes += (uint32_t)bytes;
    } else if (strcmp(reason, "encode") == 0) {
        s_dp_drop_encode_bytes += (uint32_t)bytes;
    } else {
        s_dp_drop_notconn_bytes += (uint32_t)bytes;
    }
    s_dp_drop_events++;
    if ((s_dp_drop_events % 8u) == 1u) {
        ESP_LOGW(TAG,
                 "dataplane drop[%s] %uB outbox=%d rc=%d | totals outbox=%u enqueue=%u encode=%u notconn=%u flush=%u",
                 reason, (unsigned)bytes, outbox, rc,
                 (unsigned)s_dp_drop_outbox_bytes,
                 (unsigned)s_dp_drop_enqueue_bytes,
                 (unsigned)s_dp_drop_encode_bytes,
                 (unsigned)s_dp_drop_notconn_bytes,
                 (unsigned)s_dp_flush_fail_bytes);
    }
}

static dp_send_result_t app_mqtt_dp_send(const uint8_t *data, size_t len)
{
    esp_mqtt_client_handle_t client;
    const char *topic;
    const char *body;
    size_t body_len;
    size_t olen = 0;

    if (data == NULL || len == 0 || len > 0x7FFFFFFFu) {
        return DP_FAILED;
    }
    /* 1.3-53:借出引用(client 销毁被挂起),直到本帧 enqueue 完毕才归还 */
    client = app_mqtt_client_acquire();
    if (client == NULL || !app_mqtt_connected_safe() ||
        s_dp_agg_session != atomic_load(&s_dp_session)) {
        if (client != NULL) {
            app_mqtt_client_release();
        }
        app_mqtt_dp_note_drop("notconn", len, -1, 0);
        return DP_FAILED;
    }

    /* 字节口径的 outbox 背压:遥测/属性/数据面 QoS1 都占 outbox。
     * 超过 4KB 时让路。SDK 的 -2 也发生在真正入队前。 */
    {
        int outbox = esp_mqtt_client_get_outbox_size(client);

        if (outbox > APP_MQTT_DP_OUTBOX_LIMIT) {
            app_mqtt_client_release();
            return DP_BUSY;
        }
    }

    if (app_mqtt_is_thingsboard_backend()) {
        /* 方案 A(2026-10-15):TB broker 不路由自定义主题(实测:自订自发收不到,
         * 静默丢弃)→ 上行改 v1/devices/me/telemetry,载荷 {"data":"base64"} */
        int rc = mbedtls_base64_encode((unsigned char *)s_b64_buf, sizeof(s_b64_buf),
                                       &olen, data, len);
        int n;

        if (rc != 0 || olen >= sizeof(s_b64_buf)) {
            app_mqtt_dp_note_drop("encode", len, -1, rc);
            app_mqtt_client_release();
            return DP_FAILED;
        }
        s_b64_buf[olen] = '\0';
        n = snprintf(s_telemetry_buf, sizeof(s_telemetry_buf), "{\"data\":\"%s\"}", s_b64_buf);
        if (n < 0 || (size_t)n >= sizeof(s_telemetry_buf)) {
            app_mqtt_dp_note_drop("encode", len, -1, n);
            app_mqtt_client_release();
            return DP_FAILED;
        }
        topic = "v1/devices/me/telemetry";
        body = s_telemetry_buf;
        body_len = (size_t)n;
    } else {
        /* custom 后端:原始字节走自定义主题(裸 broker 可路由) */
        topic = s_data_up_topic;
        body = (const char *)data;
        body_len = len;
    }

    {
        int rc = esp_mqtt_client_enqueue(client, topic, body, (int)body_len,
                                         APP_MQTT_DP_QOS, 0, APP_MQTT_DP_STORE);
        if (rc > 0) {
            atomic_fetch_add(&s_dp_enqueued_bytes, (unsigned)len);
            ESP_LOGD(TAG, "dataplane enqueue mid=%d bytes=%u", rc, (unsigned)len);
        } else if (rc != -2) {
            app_mqtt_dp_note_drop("enqueue", len, esp_mqtt_client_get_outbox_size(client), rc);
        }
        app_mqtt_client_release();
        if (rc == -2) return DP_BUSY;
        return rc > 0 ? DP_SENT : DP_FAILED;
    }
}

/* 任一 SDK 调用期间，管道只尝试取得聚合区，失败立即让出目的端。
 * 会话改变时满包和尾部一起淘汰，旧会话的数据不能拼进新连接。 */
static bool app_mqtt_dp_enter(void)
{
    if (atomic_flag_test_and_set(&s_dp_owner)) return false;
    unsigned session = atomic_load(&s_dp_session);
    if (s_dp_agg_session != session) {
        if (s_dp_agg_len) {
            app_mqtt_dp_note_drop("notconn", s_dp_agg_len, -1, 0);
            s_dp_flush_fail_bytes += s_dp_agg_len;
        }
        s_dp_agg_len = 0;
        s_dp_retry = false;
        s_dp_agg_session = session;
    }
    return true;
}

/* 仅发送任务调用。通知可能迟于一次定时发送，空通知不能提前发送新尾部。 */
static dp_send_result_t app_mqtt_dp_flush(bool timer)
{
    if (!app_mqtt_dp_enter()) return DP_BUSY;
    dp_send_result_t result = DP_SENT;
    if (s_dp_agg_len >= APP_MQTT_DP_AGG_BYTES || (timer && s_dp_agg_len) || s_dp_retry) {
        size_t n = s_dp_agg_len < APP_MQTT_DP_AGG_BYTES ? s_dp_agg_len : APP_MQTT_DP_AGG_BYTES;
        result = app_mqtt_dp_send(s_dp_agg, n);
        if (result == DP_BUSY) {
            TickType_t now = xTaskGetTickCount();
            if (!s_dp_retry) s_dp_busy_since = now;
            if (now - s_dp_busy_since >= pdMS_TO_TICKS(DATA_PIPE_BUSY_MS)) {
                app_mqtt_dp_note_drop("outbox", s_dp_agg_len, -1, -2);
                result = DP_FAILED;
            }
        }
        s_dp_retry = result == DP_BUSY;
        if (result == DP_SENT) {
            s_dp_agg_len -= n;
            if (s_dp_agg_len) memmove(s_dp_agg, s_dp_agg + n, s_dp_agg_len);
        } else if (result == DP_FAILED) {
            /* 满包失败时不可单独发出同次输入的后缀。 */
            s_dp_flush_fail_bytes += s_dp_agg_len;
            s_dp_agg_len = 0;
        }
    }
    atomic_flag_clear(&s_dp_owner);
    return result;
}

static size_t app_mqtt_dataplane_write(const uint8_t *data, size_t len, void *ctx)
{
    TaskHandle_t sender = (TaskHandle_t)ctx;
    if (!sender || !data || !len || len > DATA_PIPE_CHUNK_MAX) return 0;
    if (!app_mqtt_dp_enter()) return DATA_PIPE_WRITE_BUSY;

    bool online;
    bool wake = false;
    size_t accepted = DATA_PIPE_WRITE_BUSY;
    if (s_dp_agg_len < APP_MQTT_DP_AGG_BYTES && !s_dp_retry && app_mqtt_dp_try_online(&online)) {
        if (online) {
            memcpy(s_dp_agg + s_dp_agg_len, data, len);
            s_dp_agg_len += len;
            accepted = len;
            wake = s_dp_agg_len >= APP_MQTT_DP_AGG_BYTES;
        } else {
            app_mqtt_dp_note_drop("notconn", len + s_dp_agg_len, -1, 0);
            s_dp_flush_fail_bytes += s_dp_agg_len;
            s_dp_agg_len = 0;
            accepted = 0;
        }
    }
    atomic_flag_clear(&s_dp_owner);
    if (wake) xTaskNotifyGive(sender);
    return accepted;
}

static void app_mqtt_dp_flush_task(void *arg)
{
    (void)arg;
    for (;;) {
        bool timer = ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(APP_MQTT_DP_FLUSH_PERIOD_MS)) == 0;
        while (app_mqtt_dp_flush(timer) == DP_BUSY) {
            vTaskDelay(1);
        }
    }
}

static void app_mqtt_ensure_dp_flush_task(void)
{
    if (s_dp_sender != NULL) return;
    if (xTaskCreate(app_mqtt_dp_flush_task, "mqtt_dp_flush", 2560, NULL, 4, &s_dp_sender) != pdPASS) {
        s_dp_sender = NULL;
        ESP_LOGW(TAG, "mqtt_dp_flush task create failed");
    }
}

static void app_mqtt_publish_attributes(void)
{
    cJSON *root;
    char uart_frame[8];
    const esp_app_desc_t *app_desc;
    const char *fw_version;

    if (!app_mqtt_connected_safe()) {
        return;
    }
    if (app_mqtt_low_prio_defer()) {
        app_mqtt_on_io_change();
        return;
    }
    /* CMD-15 R2：一次 C 内快照，锁外构造 payload；R4：Wi-Fi 字段另取 W 快照 */
    app_mqtt_cfg_snap_t cfg;
    app_mqtt_wifi_snap_t wifi;
    app_mqtt_cfg_snapshot(&cfg);
    app_mqtt_wifi_snapshot(&wifi);
    app_mqtt_build_uart_frame_str(uart_frame, sizeof(uart_frame), &cfg);

    app_desc = esp_app_get_description();
    fw_version = (app_desc != NULL && app_desc->version[0] != '\0')
                    ? app_desc->version : "unknown";

    root = cJSON_CreateObject();
    if (root == NULL) {
        return;
    }
    cJSON_AddStringToObject(root, "fw_version",  fw_version);
    cJSON_AddStringToObject(root, "net_mode",    app_network_mode_to_string(cfg.net_mode));
    cJSON_AddStringToObject(root, "sta_ssid",    cfg.sta_ssid);
    cJSON_AddStringToObject(root, "sta_ip",      wifi.sta_ip);
    if (app_mqtt_is_thingsboard_backend()) {
        cJSON_AddStringToObject(root, "connected_ssid", wifi.connected_ssid);
        cJSON_AddNumberToObject(root, "connected_profile", wifi.connected_profile);
        cJSON_AddBoolToObject(root, "sta_connected", wifi.sta_connected);
        cJSON_AddBoolToObject(root, "sta_has_ip", wifi.sta_has_ip);
        cJSON_AddNumberToObject(root, "link_generation", wifi.link_gen);
        cJSON_AddStringToObject(root, "last_disconnect_trigger", wifi.last_trigger ? wifi.last_trigger : "none");
        cJSON_AddNumberToObject(root, "last_disconnect_generation", wifi.last_gen);
    }
    cJSON_AddStringToObject(root, "bt_mode",     app_bt_mode_to_string(cfg.bt_role));
    cJSON_AddStringToObject(root, "uart_frame",  uart_frame);
    cJSON_AddNumberToObject(root, "uart_baudrate", (double)cfg.uart_baudrate);
    {
        app_io_state_t io;

        app_io_get_state(&io);
        /* 用 *_state 命名,避免与共享属性命令键 relay_on/led_on 混淆。 */
        cJSON_AddBoolToObject(root, "relay_state", io.relay_on);
        cJSON_AddBoolToObject(root, "led_state", io.led_on);
        cJSON_AddBoolToObject(root, "input_state", io.input_active);
        cJSON_AddNumberToObject(root, "io_seq", io.seq);
        cJSON_AddStringToObject(root, "io_source", app_io_source_name(io.last_source));
        cJSON_AddNumberToObject(root, "relay_power_policy", cfg.relay_power_policy);
        cJSON_AddNumberToObject(root, "led_power_policy", cfg.led_power_policy);
    }
    app_mqtt_add_common_active_online(root);

    app_mqtt_publish_json(app_mqtt_attributes_topic(), root, false);
    cJSON_Delete(root);
}

static void app_mqtt_publish_state(void)
{
    cJSON *root;
    char uart_frame[8];

    if (!app_mqtt_connected_safe()) {
        return;
    }
    if (app_mqtt_low_prio_defer()) {
        app_mqtt_on_io_change();
        return;
    }
    /* CMD-15 R2：一次 C 内快照，锁外构造 payload；R4：Wi-Fi 字段另取 W 快照 */
    app_mqtt_cfg_snap_t cfg;
    app_mqtt_wifi_snap_t wifi;
    app_mqtt_cfg_snapshot(&cfg);
    app_mqtt_wifi_snapshot(&wifi);
    app_mqtt_build_uart_frame_str(uart_frame, sizeof(uart_frame), &cfg);

    root = cJSON_CreateObject();
    if (root == NULL) {
        return;
    }
    {
        app_io_state_t io;

        app_io_get_state(&io);
        cJSON_AddBoolToObject  (root, "relay_on",      io.relay_on);
        cJSON_AddBoolToObject  (root, "led_on",        io.led_on);
        cJSON_AddBoolToObject  (root, "input_active",  io.input_active);
        cJSON_AddNumberToObject(root, "io_seq",        io.seq);
        cJSON_AddStringToObject(root, "io_source",     app_io_source_name(io.last_source));
    }
    cJSON_AddStringToObject(root, "bt_mode",       app_bt_mode_to_string(cfg.bt_role));
    cJSON_AddStringToObject(root, "net_mode",      app_network_mode_to_string(cfg.net_mode));
    cJSON_AddBoolToObject  (root, "sta_has_ip",    wifi.sta_has_ip);
    cJSON_AddNumberToObject(root, "free_heap",     (double)esp_get_free_heap_size());
    cJSON_AddNumberToObject(root, "uart_baudrate", (double)cfg.uart_baudrate);
    cJSON_AddStringToObject(root, "uart_frame",    uart_frame);
    app_mqtt_add_common_active_online(root);

    if (app_mqtt_is_thingsboard_backend()
#if APP_TB_OTA_INSTALL
        && !ota_tx_trial()
#endif
    ) {
        const esp_app_desc_t *app = esp_app_get_description();
        if (!app_ota_tb_add_current(root, app ? app->version : NULL)) {
            ESP_LOGW(TAG, "OTA version telemetry incomplete");
        }
    }
    app_mqtt_publish_json(app_mqtt_telemetry_topic(), root, true);
    cJSON_Delete(root);
}

/* ---------------------------------------------------------------------------
 * 1.3-31/1.3-32 命令面:METHOD 分发与统一层执行已抽到命令内核 cmd.c
 * (MQTT RPC 与 BLE CMD 特征共用同一分发器)。本函数只承担 MQTT transport:
 * 主题判定、RPC 限频(仅 RPC 主题,属性消息不占槽)、响应发布、先回包后重启。
 * ------------------------------------------------------------------------- */
static int64_t s_last_cmd_ms = 0;
/* DEF-MQTT-001(2026-11-05):受理回包 ACK 闸门。
 * MQTT 源 network.tryconnect 的受理回包若在 defer 未放行前发布,重启一执行
 * (QoS1 未 ACK)回包就丢,发起端不会发 apply → 孤儿 trial 占槽。
 * 做法:publish 记下 msg_id;重启任务在执行 rebuild 前等待该 msg_id 的
 * MQTT_EVENT_PUBLISHED(~1s 定时器兜底),不阻塞 esp-mqtt 事件任务。 */
static volatile int s_pending_resp_msg_id = 0;
static EventGroupHandle_t s_ack_gate_events = NULL;
static StaticEventGroup_t s_ack_gate_events_buf;
static esp_timer_handle_t s_ack_gate_timer = NULL;
#define APP_MQTT_ACK_GATE_BIT BIT0
#define APP_MQTT_RESP_PUBLISHED_BIT BIT1
#define APP_MQTT_ACK_GATE_TIMEOUT_MS 1000
#define APP_MQTT_RESP_PUBLISHED_WAIT_MS 300

static void app_mqtt_ack_gate_timeout(void *arg);

/* 兜底:1s 内没等到 PUBACK,照样放行(不阻塞),只记超时。 */
static void app_mqtt_ack_gate_timeout(void *arg)
{
    int pending;

    (void)arg;
    app_mqtt_lock();
    pending = s_pending_resp_msg_id;
    app_mqtt_unlock();
    ESP_LOGW(TAG, "resp_ack_timeout msg_id=%d", pending);
    if (s_ack_gate_events != NULL) {
        xEventGroupSetBits(s_ack_gate_events, APP_MQTT_ACK_GATE_BIT);
    }
}

static void app_mqtt_ack_gate_setup(void)
{
    if (s_ack_gate_events == NULL) {
        s_ack_gate_events = xEventGroupCreateStatic(&s_ack_gate_events_buf);
    }
    if (s_ack_gate_timer == NULL) {
        const esp_timer_create_args_t args = {
            .callback = app_mqtt_ack_gate_timeout,
            .name = "mqtt_ack_gate",
        };
        if (esp_timer_create(&args, &s_ack_gate_timer) != ESP_OK) {
            s_ack_gate_timer = NULL;
        }
    }
    if (s_ack_gate_events != NULL) {
        xEventGroupClearBits(s_ack_gate_events, APP_MQTT_ACK_GATE_BIT);
    }
}

/* 武装闸门:publish 拿到 msg_id 后调用(仅在 defer 生效时——即网络事务在飞)。 */
static void app_mqtt_arm_resp_ack_gate(int msg_id)
{
    if (msg_id < 0) {
        return;
    }
    app_mqtt_ack_gate_setup();
    if (s_ack_gate_events == NULL) {
        return;
    }
    app_mqtt_lock();
    s_pending_resp_msg_id = msg_id;
    app_mqtt_unlock();
    if (s_ack_gate_timer != NULL) {
        (void)esp_timer_stop(s_ack_gate_timer);
        (void)esp_timer_start_once(s_ack_gate_timer,
                                   (uint64_t)APP_MQTT_ACK_GATE_TIMEOUT_MS * 1000ULL);
    }
    ESP_LOGI(TAG, "resp ack gate armed msg_id=%d", msg_id);
}

/* PUBACK 到达:msg_id 匹配则提前放行。在 esp-mqtt 事件任务里调用(只置位,不阻塞)。 */
static void app_mqtt_ack_gate_on_published(int msg_id)
{
    int pending;

    app_mqtt_lock();
    pending = s_pending_resp_msg_id;
    if (pending != 0 && pending == msg_id) {
        s_pending_resp_msg_id = 0;
    }
    app_mqtt_unlock();
    if (pending != 0 && pending == msg_id && s_ack_gate_events != NULL) {
        if (s_ack_gate_timer != NULL) {
            (void)esp_timer_stop(s_ack_gate_timer);
        }
        ESP_LOGW(TAG, "resp acked msg_id=%d", msg_id);
        xEventGroupSetBits(s_ack_gate_events, APP_MQTT_ACK_GATE_BIT);
    }
}

static void app_mqtt_wait_resp_ack_gate(void);

/* 工作线程侧(DEF-MQTT-001 调整):先清位,避免上一笔回包的信号被误用。 */
void app_mqtt_resp_delivery_begin(void)
{
    app_mqtt_ack_gate_setup();
    if (s_ack_gate_events != NULL) {
        /* 评审口子 2:begin 时刻本 trial 尚未 publish,任何已置的位都是上一笔
         * 回包的陈旧信号(例如 defer 期间被武装、PUBACK 到达但无人消费),
         * 必须一并清掉,否则下一个 tryconnect 的 ② 会瞬间假通过。 */
        xEventGroupClearBits(s_ack_gate_events,
                             APP_MQTT_RESP_PUBLISHED_BIT | APP_MQTT_ACK_GATE_BIT);
    }
}

/* 工作线程侧两段等待:1) 回包已发布(≤300ms) 2) 已被 broker ACK(≤1.2s)。
 * 在 tryconnect 的 run_fn 里、第一次动 WiFi 之前调用;不在 esp-mqtt 事件任务,
 * 可以安全阻塞。两段都超时也放行(不阻塞试验),由 TTL 安全网兜底。 */
void app_mqtt_wait_resp_delivery(void)
{
    if (s_ack_gate_events == NULL) {
        return;
    }
    (void)xEventGroupWaitBits(s_ack_gate_events, APP_MQTT_RESP_PUBLISHED_BIT,
                              pdTRUE, pdFALSE,
                              pdMS_TO_TICKS(APP_MQTT_RESP_PUBLISHED_WAIT_MS));
    app_mqtt_wait_resp_ack_gate();
}

/* 重启任务侧:有未确认回包时最多等 APP_MQTT_ACK_GATE_TIMEOUT_MS(不阻塞事件任务)。 */
static void app_mqtt_wait_resp_ack_gate(void)
{
    int pending;

    app_mqtt_lock();
    pending = s_pending_resp_msg_id;
    app_mqtt_unlock();
    if (pending == 0 || s_ack_gate_events == NULL) {
        return;
    }
    xEventGroupWaitBits(s_ack_gate_events, APP_MQTT_ACK_GATE_BIT, pdTRUE, pdFALSE,
                        pdMS_TO_TICKS(APP_MQTT_ACK_GATE_TIMEOUT_MS + 200));
    app_mqtt_lock();
    pending = s_pending_resp_msg_id;
    s_pending_resp_msg_id = 0;
    app_mqtt_unlock();
    ESP_LOGW(TAG, "resp ack gate released msg_id=%d (%s)", pending,
             pending != 0 ? "timeout" : "acked");
}

static void app_mqtt_publish_command_response(const char *topic, cJSON *resp)
{
    esp_mqtt_client_handle_t client;
    char *body;

    if (topic == NULL || resp == NULL) {
        return;
    }
    client = app_mqtt_client_safe();
    if (client == NULL) {
        return;
    }
    body = cJSON_PrintUnformatted(resp);
    if (body == NULL) {
        return;
    }
    ESP_LOGI(TAG, "rpc resp -> %s: %.256s", topic, body);
    {
        int msg_id = esp_mqtt_client_publish(client, topic, body, 0, 1, 0);

        /* DEF-MQTT-001:回包已入队 —— 先无条件置 published 位,worker 侧
         * 靠它判断"发布动作已完成",再等 PUBACK;仅当 defer 生效时武装闸门。 */
        /* 顺序要求(评审口子 1):先武装闸门、再置 PUBLISHED 位。
         * worker 见到位后立即进 ②,若此时 pending 还没写入就会直通。 */
        if (msg_id >= 0 && app_mqtt_restart_is_deferred()) {
            app_mqtt_arm_resp_ack_gate(msg_id);
        }
        app_mqtt_ack_gate_setup();
        if (s_ack_gate_events != NULL) {
            xEventGroupSetBits(s_ack_gate_events, APP_MQTT_RESP_PUBLISHED_BIT);
        }
    }
    cJSON_free(body);
}

static cJSON *app_mqtt_v1_error(const app_cmd_v1_id_t *id, const char *code, const char *message)
{
    cJSON *root = cJSON_CreateObject();
    cJSON *error;

    if (root == NULL) {
        return NULL;
    }
    if (id != NULL && !app_cmd_v1_id_add(root, id)) {
        ESP_LOGW(TAG, "v1 error response: id add failed");
    }
    cJSON_AddBoolToObject(root, "ok", false);
    error = cJSON_AddObjectToObject(root, "error");
    if (error != NULL) {
        cJSON_AddStringToObject(error, "code", code != NULL ? code : "internal_error");
        cJSON_AddStringToObject(error, "message", message != NULL ? message : "");
    }
    return root;
}

static cJSON *app_mqtt_v1_ok(const app_cmd_v1_id_t *id, cJSON *result)
{
    cJSON *root = cJSON_CreateObject();

    if (root == NULL) {
        cJSON_Delete(result);
        return NULL;
    }
    if (id != NULL && !app_cmd_v1_id_add(root, id)) {
        ESP_LOGW(TAG, "v1 response: id add failed");
    }
    cJSON_AddBoolToObject(root, "ok", true);
    if (result != NULL) {
        cJSON_AddItemToObject(root, "data", result);
    }
    return root;
}

/* MQTT v1 adapter: shared registry; transport keeps only framing/auth.
 * id 已在校验/限频/版本判断中统一使用,这里不再从 root 重新提取。 */
static cJSON *app_mqtt_execute_v1(const cJSON *root, const cJSON *tb_wrapper,
                                   const app_cmd_v1_id_t *id, app_cmd_result_t *out)
{
    const cJSON *cmd_item = cJSON_GetObjectItemCaseSensitive(root, "cmd");
    const cJSON *args_item = cJSON_GetObjectItemCaseSensitive(root, "args");
    const char *cmd;
    app_cmd_context_t ctx = app_cmd_ctx_entry(APP_CMD_SOURCE_MQTT);
    cJSON *result = NULL;
    const char *err = NULL;

    if (!cJSON_IsString(cmd_item) || cmd_item->valuestring == NULL ||
        !cJSON_IsObject(args_item)) {
        return app_mqtt_v1_error(id, "invalid_argument", "cmd/args required");
    }
    cmd = cmd_item->valuestring;
    if (tb_wrapper != NULL) {
        const cJSON *method = cJSON_GetObjectItemCaseSensitive(tb_wrapper, "method");

        if (!cJSON_IsString(method) || method->valuestring == NULL ||
            strcmp(method->valuestring, cmd) != 0) {
            return app_mqtt_v1_error(id, "invalid_argument", "method must match params.cmd");
        }
    }
    ctx.auth_level = APP_CMD_AUTH_LOCAL_TOKEN;

    if (!app_cmd_v1_allowed(&ctx, cmd)) {
        return app_mqtt_v1_error(id,
                                 app_cmd_v1_internal_method(cmd) != NULL ? "forbidden"
                                                                         : "unknown_command",
                                 cmd);
    }
    if (!app_cmd_v1_execute(&ctx, cmd, args_item, &result, out, &err)) {
        cJSON_Delete(result);
        cJSON *reply = app_mqtt_v1_error(id, app_cmd_v1_error_code(err), err);
        if (reply && out && out->conflict_revision) {
            cJSON *error = cJSON_GetObjectItemCaseSensitive(reply, "error");
            if (error) {
                cJSON_AddStringToObject(error, "domain", "mqtt");
                cJSON_AddNumberToObject(error, "current_revision", out->conflict_revision);
            }
        }
        return reply;
    }
    return app_mqtt_v1_ok(id, result);
}

static void app_mqtt_apply_command(const char *topic, const char *payload, int data_len)
{
    const size_t prefix_len = sizeof(APP_MQTT_TB_RPC_PREFIX) - 1;
    char response_topic[128];
    bool is_tb;
    const cJSON *request;
    const cJSON *version;
    app_cmd_v1_id_t id = {0};
    app_cmd_result_t out = {0};
    cJSON *resp = NULL;
    cJSON *root;
    int64_t now_ms;
    size_t payload_len;

    if (topic == NULL || payload == NULL) {
        return;
    }
    is_tb = strncmp(topic, APP_MQTT_TB_RPC_PREFIX, prefix_len) == 0;
    if (is_tb) {
        /* 主题后缀由平台配对，不能替代 v1 的业务 id。 */
        const char *request_id = topic + prefix_len;

        if (*request_id == '\0' || strchr(request_id, '/') != NULL) {
            return;
        }
        snprintf(response_topic, sizeof(response_topic),
                 "v1/devices/me/rpc/response/%s", request_id);
    } else if (strcmp(topic, APP_MQTT_CUSTOM_RPC) == 0) {
        snprintf(response_topic, sizeof(response_topic), "%s/resp", APP_MQTT_CUSTOM_RPC);
    } else {
        return;
    }

    payload_len = data_len < 0 ? strlen(payload) : (size_t)data_len;
    root = cJSON_ParseWithLength(payload, payload_len);
    if (root == NULL) {
        int preview_len = (int)payload_len;

        if (preview_len > 96) {
            preview_len = 96;
        }
        ESP_LOGW(TAG, "JSON parse failed, len=%u payload_preview='%.*s'",
                 (unsigned)payload_len, preview_len, payload ? payload : "");
        return;
    }

    /* DP-07:只借用一层 params，root 始终持有整棵树。顶层只要有 version
     * 就按原生请求校验，错误版本不得回退到内层执行。 */
    request = root;
    version = cJSON_GetObjectItemCaseSensitive(root, "version");
    if (is_tb && version == NULL) {
        const cJSON *params = cJSON_GetObjectItemCaseSensitive(root, "params");

        if (cJSON_IsObject(params)) {
            request = params;
            version = cJSON_GetObjectItemCaseSensitive(request, "version");
        }
    }
    if (!cJSON_IsString(version) || version->valuestring == NULL) {
        /* 未识别到 v1 时沿用旧拒绝格式，不将裸 method/params 当成命令。 */
        const cJSON *rej_id = cJSON_GetObjectItemCaseSensitive(root, "id");

        resp = cJSON_CreateObject();
        if (resp != NULL) {
            if (cJSON_IsNumber(rej_id)) {
                cJSON_AddNumberToObject(resp, "id", rej_id->valuedouble);
            }
            cJSON_AddBoolToObject(resp, "success", false);
            cJSON_AddStringToObject(resp, "error", "unsupported_version");
        }
        goto respond;
    }

    /* PROTO-ID-01:检查整份原文，非法 id 和 U+0000 不回显 id，不占限频配额。 */
    if (app_cmd_v1_raw_has_nul_escape(payload, payload_len)) {
        resp = app_mqtt_v1_error(NULL, "invalid_argument", "request contains U+0000");
        goto respond;
    }
    if (!app_cmd_v1_id_from_root(request, &id)) {
        resp = app_mqtt_v1_error(NULL, "invalid_argument", "id required");
        goto respond;
    }

    /* 原生和平台包装共用 MQTT 的 200 ms 窗口。 */
    now_ms = esp_timer_get_time() / 1000;
    if (now_ms - s_last_cmd_ms < 200) {
        ESP_LOGW(TAG, "cloud cmd rate limited (last=%lldms)", (long long)s_last_cmd_ms);
        resp = app_mqtt_v1_error(&id, "rate_limited", "rate_limited");
        goto respond;
    }
    s_last_cmd_ms = now_ms;
    if (strcmp(version->valuestring, "1.0") != 0) {
        resp = app_mqtt_v1_error(&id, "unsupported_version", version->valuestring);
    } else {
        resp = app_mqtt_execute_v1(request, request == root ? NULL : root, &id, &out);
    }

respond:
    if (resp != NULL) {
        app_mqtt_publish_command_response(response_topic, resp);
    }
    cJSON_Delete(resp);
    cJSON_Delete(root);
    /* 保存已经完成。先尝试发布回复，不能在 MQTT 事件任务中等待自己的 PUBACK。 */
    if (out.reboot_after_response) {
        app_reboot_schedule("mqtt_cmd_reboot");
    }
}

/* TB 实时属性的 data 是一次性字节流，连接建立时不请求历史快照。 */
static void app_mqtt_apply_shared_attrs(const cJSON *shared, data_pipe_input_t input)
{
    const cJSON *data_item;

    if (!cJSON_IsObject(shared)) {
        return;
    }
    data_item = cJSON_GetObjectItemCaseSensitive(shared, "data");
    if (cJSON_IsString(data_item) && data_item->valuestring != NULL) {
        size_t olen = 0;
        int rc = mbedtls_base64_decode(s_down_decode_buf, sizeof(s_down_decode_buf), &olen,
                                       (const unsigned char *)data_item->valuestring,
                                       strlen(data_item->valuestring));

        if (rc == 0 && olen > 0) {
            ESP_LOGD(TAG, "shared data -> pipe: %u bytes", (unsigned)olen);
            data_pipe_feed_at(DATA_PORT_MQTT, s_down_decode_buf, olen, input);
        } else {
            ESP_LOGW(TAG, "downlink base64 decode failed (rc=%d)", rc);
        }
    }
}

static void app_mqtt_republish_boost_task(void *arg)
{
    (void)arg;
    for (;;) {
        BaseType_t notified;
        TickType_t deadline;
        EventBits_t stop_bits;

        notified = xTaskNotifyWaitIndexed(0, 0, ULONG_MAX, NULL, portMAX_DELAY);
        if (notified == pdPASS) {
            deadline = xTaskGetTickCount() + pdMS_TO_TICKS(3000);
        } else {
            continue;
        }

        for (;;) {
            TickType_t now = xTaskGetTickCount();
            TickType_t remaining;
            stop_bits = xEventGroupGetBits(s_mqtt.stop_events);
            if ((stop_bits & MQTT_STOP_EVENT_BOOST) != 0) {
                ESP_LOGI(TAG, "Boost task exiting on stop event");
                xEventGroupClearBits(s_mqtt.stop_events, MQTT_STOP_EVENT_BOOST);
                app_mqtt_lock();
                s_mqtt.boost_task = NULL;
                app_mqtt_unlock();
                vTaskDelete(NULL);
                return;
            }
            if (now >= deadline) {
                break;
            }
            remaining = deadline - now;
            notified = xTaskNotifyWaitIndexed(0, 0, ULONG_MAX, NULL, remaining);
            if (notified == pdPASS) {
                deadline = xTaskGetTickCount() + pdMS_TO_TICKS(3000);
            }
        }

        stop_bits = xEventGroupGetBits(s_mqtt.stop_events);
        if ((stop_bits & MQTT_STOP_EVENT_BOOST) != 0) {
            ESP_LOGI(TAG, "Boost task exiting on stop event");
            xEventGroupClearBits(s_mqtt.stop_events, MQTT_STOP_EVENT_BOOST);
            app_mqtt_lock();
            s_mqtt.boost_task = NULL;
            app_mqtt_unlock();
            vTaskDelete(NULL);
            return;
        }
        if (app_mqtt_connected_safe()) {
            ESP_LOGI(TAG, "3s boost: re-publish attributes + state to ensure liveness");
            app_mqtt_publish_attributes();
            app_mqtt_publish_state();
        }
    }
}

static bool app_mqtt_schedule_boost(void)
{
    TaskHandle_t h;
    BaseType_t rt;
    app_mqtt_ensure_runtime_init();
    app_mqtt_lock();
    h = (TaskHandle_t)s_mqtt.boost_task;
    if (h != NULL) {
        app_mqtt_unlock();
        xTaskNotifyGive(h);
        return true;
    }
    app_mqtt_unlock();
    xEventGroupClearBits(s_mqtt.stop_events, MQTT_STOP_EVENT_BOOST);
    rt = xTaskCreate(app_mqtt_republish_boost_task, "mqtt_boost", 2560, NULL, 4, &h);
    if (rt != pdPASS) {
        ESP_LOGW(TAG, "Failed to create mqtt_boost task");
        app_copy_string(s_mqtt.last_error, sizeof(s_mqtt.last_error), "boost_task_failed");
        return false;
    }
    app_mqtt_lock();
    if (s_mqtt.boost_task == NULL) {
        s_mqtt.boost_task = h;
    }
    app_mqtt_unlock();
    xTaskNotifyGive(h);
    return true;
}

/* ---- 应用层重连退避 ----
 * 关闭 esp-mqtt 内建固定 5s 自动重连后,由 mqtt_restart 任务按指数退避重连:
 * 连接正常时的配置变更仅等 2s(step=0);连续失败 5→10→20→30s。
 * s_restart_backoff_step 仅该任务自增、由 MQTT_EVENT_CONNECTED 复位(单写者,无需加锁)。
 * 注意:step=0 同时是"连接成功复位"与"poke 立即推进"的共享信号,
 * 因此 commit 点另用 restart intent 判断请求是否已过时(见下)。 */
#define APP_MQTT_BACKOFF_MAX_STEP 6
static uint8_t s_restart_backoff_step = 0;

/* Restart intent: 请求来源分级,合并时取最大值。
 * POKE   = netcheck poke,commit 时已连接则可跳过;
 * ENSURE = GOT_IP/DISCONNECTED/defer_end/boot 等"确保在线"请求;
 * FORCED = 配置变更(MQTT 域),永不可跳过。 */
typedef enum {
    APP_MQTT_RESTART_INTENT_NONE = 0,
    APP_MQTT_RESTART_INTENT_POKE,
    APP_MQTT_RESTART_INTENT_ENSURE,
    APP_MQTT_RESTART_INTENT_FORCED,
} app_mqtt_restart_intent_t;

static app_mqtt_restart_intent_t s_restart_intent = APP_MQTT_RESTART_INTENT_NONE;
static app_mqtt_restart_intent_t s_restart_pending_intent = APP_MQTT_RESTART_INTENT_NONE;
/* poke 的 latch:高于 poke 的意图(ENSURE/FORCED)先被 apply 消费后,
 * 排队中的 poke 通知仍要能识别并跳过,因此不能只靠 s_restart_intent。 */
static bool s_restart_poke_queued = false;
static bool s_restart_pending_poke_queued = false;

static bool app_mqtt_schedule_restart_intent(app_mqtt_restart_intent_t intent,
                                             bool poke_queued);

/* G3 operation 冲突协调：只延迟客户端重建，不延迟连接状态记录/stop。 */
#define APP_MQTT_RESTART_DEFER_MAX_MS 15000
static bool s_restart_deferred = false;
static bool s_restart_pending = false;
static uint8_t s_restart_defer_depth = 0;
static bool s_restart_active = false;
static esp_timer_handle_t s_restart_defer_timer = NULL;


static void app_mqtt_defer_timeout(void *arg);

static bool app_mqtt_defer_timer_ensure(void)
{
    const esp_timer_create_args_t args = {
        .callback = app_mqtt_defer_timeout,
        .name = "mqtt_defer",
    };
    esp_err_t err;

    if (s_restart_defer_timer != NULL) {
        return true;
    }
    err = esp_timer_create(&args, &s_restart_defer_timer);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "defer timer create failed: %s", esp_err_to_name(err));
        s_restart_defer_timer = NULL;
        return false;
    }
    return true;
}

static void app_mqtt_defer_timeout(void *arg)
{
    bool pending = false;
    bool pending_poke = false;
    app_mqtt_restart_intent_t pending_intent = APP_MQTT_RESTART_INTENT_NONE;

    (void)arg;
    app_mqtt_lock();
    if (s_restart_deferred) {
        s_restart_deferred = false;
        s_restart_defer_depth = 0;
        pending = s_restart_pending;
        pending_intent = s_restart_pending_intent;
        pending_poke = s_restart_pending_poke_queued;
        s_restart_pending = false;
        s_restart_pending_intent = APP_MQTT_RESTART_INTENT_NONE;
        s_restart_pending_poke_queued = false;
    }
    app_mqtt_unlock();
    if (pending) {
        ESP_LOGW(TAG, "restart defer timeout: release pending restart");
        (void)app_mqtt_schedule_restart_intent(pending_intent, pending_poke);
    }
}

bool app_mqtt_restart_is_deferred(void)
{
    bool deferred;

    app_mqtt_lock();
    deferred = s_restart_deferred;
    app_mqtt_unlock();
    return deferred;
}

bool app_mqtt_restart_is_pending(void)
{
    bool pending;

    app_mqtt_lock();
    pending = s_restart_pending;
    app_mqtt_unlock();
    return pending;
}

esp_err_t app_mqtt_defer_restart_begin(void)
{
    bool first = false;

    if (!s_mqtt.started) {
        return ESP_OK;
    }
    if (!app_mqtt_defer_timer_ensure()) {
        return ESP_ERR_NO_MEM;
    }

    app_mqtt_lock();
    if (s_restart_active) {
        app_mqtt_unlock();
        return ESP_ERR_INVALID_STATE;   /* 已有 rebuild 在跑，operation 需稍后重试 */
    }
    s_restart_defer_depth++;
    if (s_restart_defer_depth == 1) {
        s_restart_deferred = true;
        first = true;
    }
    app_mqtt_unlock();

    if (first) {
        esp_err_t err;

        (void)esp_timer_stop(s_restart_defer_timer);
        err = esp_timer_start_once(s_restart_defer_timer,
                                   (uint64_t)APP_MQTT_RESTART_DEFER_MAX_MS * 1000ULL);
        if (err != ESP_OK) {
            app_mqtt_lock();
            if (s_restart_defer_depth > 0) {
                s_restart_defer_depth--;
            }
            if (s_restart_defer_depth == 0) {
                s_restart_deferred = false;
            }
            app_mqtt_unlock();
            return err;
        }
        ESP_LOGI(TAG, "restart deferred (max %ums)", APP_MQTT_RESTART_DEFER_MAX_MS);
    }
    return ESP_OK;
}

/* DEF-MQTT-001 诊断:定位"谁在 defer 上限前提前放行重启"。 */
void app_mqtt_defer_restart_end_at(const char *site)
{
    uint8_t depth;

    app_mqtt_lock();
    depth = s_restart_defer_depth;
    app_mqtt_unlock();
    ESP_LOGI(TAG, "defer_end site=%s depth_before=%u", site != NULL ? site : "-",
             (unsigned)depth);
    app_mqtt_defer_restart_end();
}

void app_mqtt_defer_restart_end(void)
{
    bool last = false;
    bool pending = false;
    bool pending_poke = false;
    app_mqtt_restart_intent_t pending_intent = APP_MQTT_RESTART_INTENT_NONE;

    app_mqtt_lock();
    if (s_restart_defer_depth > 0) {
        s_restart_defer_depth--;
    }
    if (s_restart_defer_depth == 0 && s_restart_deferred) {
        s_restart_deferred = false;
        last = true;
        pending = s_restart_pending;
        pending_intent = s_restart_pending_intent;
        pending_poke = s_restart_pending_poke_queued;
        s_restart_pending = false;
        s_restart_pending_intent = APP_MQTT_RESTART_INTENT_NONE;
        s_restart_pending_poke_queued = false;
    }
    app_mqtt_unlock();

    if (last) {
        if (s_restart_defer_timer != NULL) {
            (void)esp_timer_stop(s_restart_defer_timer);
        }
        ESP_LOGI(TAG, "restart defer end pending=%d intent=%d",
                 (int)pending, (int)pending_intent);
        if (pending) {
            /* 保留合并前的最大意图:纯 poke 请求在 defer 结束后仍可被
             * "已连接"判定跳过;配置变更(FORCED)合并后仍必定重建。 */
            (void)app_mqtt_schedule_restart_intent(pending_intent, pending_poke);
        }
    }
}

static uint32_t app_mqtt_backoff_delay_ms(uint8_t step)
{
    /* 1.3-36 调整:原 {200ms,1s,2s,4s,8s,16s,30s} 在 broker 不可达时前 2 分钟
     * 内连发 6+ 次连接尝试,每次尝试 5s 内把 free 堆压到 ~2KB,正好砸在用户
     * 开机后打开配置页的时段(页面 503/半截)。起步提到 2s(配置变更后 2s
     * 内仍会重连),随后拉开到 5s/10s/20s/30s,给堆留出恢复窗口。 */
    static const uint32_t table[] = { 2000, 5000, 10000, 20000, 30000, 30000, 30000 };

    if (step >= sizeof(table) / sizeof(table[0])) {
        step = (uint8_t)(sizeof(table) / sizeof(table[0]) - 1);
    }
    return table[step];
}

static app_mqtt_event_error_type_t app_mqtt_map_error_type(esp_mqtt_error_type_t type)
{
    switch (type) {
    case MQTT_ERROR_TYPE_TCP_TRANSPORT:
        return APP_MQTT_EVENT_ERROR_TCP_TRANSPORT;
    case MQTT_ERROR_TYPE_CONNECTION_REFUSED:
        return APP_MQTT_EVENT_ERROR_CONNECTION_REFUSED;
    case MQTT_ERROR_TYPE_SUBSCRIBE_FAILED:
        return APP_MQTT_EVENT_ERROR_SUBSCRIBE_FAILED;
    case MQTT_ERROR_TYPE_NONE:
    default:
        return APP_MQTT_EVENT_ERROR_OTHER;
    }
}

/* DP-01: only the active client's serialized callbacks touch this state.
 * Reuse the former event payload buffer; don't hold M during dispatch. */
static app_mqtt_rx_t s_rx;

/* SUBACK precedes the first pull. Newer requests supersede old replies,
 * including a late initial snapshot after a live change. Only the serialized
 * SDK callback mutates the request state. Generation is captured under C
 * with the MQTT settings and copied under M when installing this client. */
static uint32_t s_cloud_generation;
static uint32_t s_cloud_request;
static bool s_cloud_pending;
static int s_cloud_subscription = -1;

/* The response subscription is shared; each consumer owns its own pending
 * request. M protects the serial, OTA request and retry budget across
 * the MQTT callback and the telemetry tick. Only the callback uses ready. */
#define OTA_INITIAL_RETRIES 2u
static unsigned s_ota_initial_left;
static uint32_t s_attr_serial;
static uint32_t s_ota_request;
static bool s_ota_ready;

static uint32_t next_attr_id(void)
{
    if (++s_attr_serial == 0) ++s_attr_serial;
    return s_attr_serial;
}

static uint32_t ota_now_ms(void)
{
    return (uint32_t)(esp_timer_get_time() / 1000);
}

#if APP_TB_OTA_INSTALL
static int ota_state(esp_mqtt_client_handle_t client, const char *state, const char *error)
{
    /* Only firmware constants and a validated release version are interpolated. */
    char body[192];
    int n;
    if (error)
        n = snprintf(body, sizeof(body), "{\"fw_state\":\"FAILED\",\"fw_error\":\"%s\"}", error);
    else if (!strcmp(state, "UPDATED"))
        n = snprintf(body, sizeof(body), "{\"fw_state\":\"UPDATED\",\"fw_error\":\"\","
                     "\"current_fw_title\":\"" APP_OTA_TB_TITLE "\",\"current_fw_version\":\"%s\"}",
                     esp_app_get_description()->version);
    else
        n = snprintf(body, sizeof(body), "{\"fw_state\":\"%s\",\"fw_error\":\"\"}", state);
    if (n <= 0 || (size_t)n >= sizeof(body)) return -1;
    return esp_mqtt_client_enqueue(client, "v1/devices/me/telemetry", body, n, 1, 0, true);
}

static void ota_progress(esp_mqtt_client_handle_t client, const char *status)
{
    if (!strcmp(status, "receiving")) {
        ota_state(client, "DOWNLOADING", NULL);
    } else if (!strcmp(status, "flash_verified")) {
        ota_state(client, "DOWNLOADED", NULL);
        ota_state(client, "VERIFIED", NULL);
    } else if (!strcmp(status, "boot_selected")) {
        ota_state(client, "UPDATING", NULL);
    } else if (strcmp(status, "idle") && strcmp(status, "select_failed") &&
               strcmp(status, "metadata_timeout")) {
        ota_state(client, "FAILED", status);
    }
}
#endif

/* Diagnostics use a snapshot taken under M. Format and enqueue unlocked.
 * Never replay DOWNLOADING at a milestone or overwrite the last transfer
 * counters with zeroes when the newly booted image receives "current". */
static int ota_rx_json(char *body, size_t cap, const ota_dl_action_t *a)
{
    const char *status = a->milestone ? "receiving" : a->status;
    if (!strcmp(status, "idle") || (!a->bytes && !strcmp(status, "metadata_timeout")))
        return snprintf(body, cap, "{\"ota_rx_status\":\"%s\"}", status);

    uint64_t bps = a->elapsed_ms ? (uint64_t)a->bytes * 8000u / a->elapsed_ms : 0;
    return snprintf(body, cap,
                    "{\"ota_rx_status\":\"%s\",\"ota_rx_bytes\":%u,\"ota_rx_request\":%u,"
                    "\"ota_progress\":%u,\"ota_speed_bps\":%u,\"ota_elapsed_s\":%u}",
                    status, (unsigned)a->bytes, (unsigned)a->id, (unsigned)a->percent,
                    (unsigned)(bps > UINT32_MAX ? UINT32_MAX : bps),
                    (unsigned)(a->elapsed_ms / 1000u));
}

/* Never call the MQTT SDK with M held. A retry racing a response may
 * duplicate that request; only the exact current index can enter the hash. */
static void ota_emit(esp_mqtt_client_handle_t client, ota_dl_action_t a)
{
    if (a.status || a.milestone) {
        char body[208];
#if APP_TB_OTA_INSTALL
        if (a.status) ota_progress(client, a.status);
#endif
        int len = ota_rx_json(body, sizeof(body), &a);
        if (a.status) ESP_LOGI(TAG, "OTA RX %s bytes=%u", a.status, (unsigned)a.bytes);
        if (len <= 0 || (size_t)len >= sizeof(body) ||
            esp_mqtt_client_enqueue(client, "v1/devices/me/telemetry", body,
                                    len, 1, 0, true) < 0) {
            ESP_LOGW(TAG, "OTA RX report not queued");
        }
    }
    if (a.request) {
        char topic[56], size[12];
        snprintf(topic, sizeof(topic), "v2/fw/request/%u/chunk/%u",
                 (unsigned)a.id, (unsigned)a.chunk);
        int n = snprintf(size, sizeof(size), "%u", OTA_DL_BLOCK);
        if (esp_mqtt_client_enqueue(client, topic, size, n, 1, 0, true) < 0)
            ESP_LOGW(TAG, "OTA request not queued, waiting for timeout");
    }
}

/* M held. Only the first snapshot after a successful attribute SUBACK
 * may spend this budget. A live update or transaction query supersedes it. */
static void ota_reset_query_locked(void)
{
    s_ota_request = 0;
    s_ota_initial_left = 0;
}

static uint32_t ota_reserve_query_locked(uint32_t now)
{
    ota_dl_refresh(now);
    s_ota_request = next_attr_id();
    return s_ota_request;
}

/* Never call the SDK under M. A newer query may win during enqueue. */
static void ota_enqueue_query(esp_mqtt_client_handle_t client, uint32_t id)
{
    char topic[56];
    snprintf(topic, sizeof(topic), "v1/devices/me/attributes/request/%u", (unsigned)id);
    if (esp_mqtt_client_enqueue(client, topic, APP_OTA_TB_QUERY,
                                sizeof(APP_OTA_TB_QUERY) - 1, 1, 0, true) < 0) {
        app_mqtt_lock();
        if (s_ota_request == id) s_ota_request = 0; /* keep the timeout armed */
        app_mqtt_unlock();
        ESP_LOGW(TAG, "OTA metadata request not queued");
    }
}

static void ota_tick(void)
{
    if (!app_mqtt_is_thingsboard_backend()) return;
    esp_mqtt_client_handle_t client = app_mqtt_client_acquire();
    if (!client) return;
    app_mqtt_lock();
    bool current = s_mqtt.connected && app_mqtt_event_is_current(client, s_mqtt.client);
    uint32_t now = ota_now_ms(), retry = 0;
    ota_dl_action_t a = current ? ota_dl_poll(now) : (ota_dl_action_t){0};
    if (a.status && !strcmp(a.status, "metadata_timeout")) {
        s_ota_request = 0;
        if (s_ota_initial_left) {
            --s_ota_initial_left;
            retry = ota_reserve_query_locked(now);
        }
    }
    app_mqtt_unlock();
    if (retry) ota_enqueue_query(client, retry);
    else ota_emit(client, a);
    app_mqtt_client_release();
}

#if APP_TB_OTA_INSTALL
static ota_dl_action_t ota_execute(ota_dl_action_t a, const void *data, size_t len)
{
    if (!a.io) return a;
    const char *error = ota_dl_run_io(a, data, len);
    app_mqtt_lock();
    a = ota_dl_io_done(a, error, ota_now_ms());
    app_mqtt_unlock();
    return a;
}

static void app_mqtt_request_ota(esp_mqtt_client_handle_t client);
#endif

static void ota_receive(esp_mqtt_client_handle_t client, const char *topic,
                        const void *bytes, size_t len)
{
    app_mqtt_lock();
    bool current = s_mqtt.connected && app_mqtt_event_is_current(client, s_mqtt.client);
    ota_dl_action_t a = current ? ota_dl_input(topic, bytes, len, ota_now_ms())
                                : (ota_dl_action_t){0};
    app_mqtt_unlock();
#if APP_TB_OTA_INSTALL
    a = ota_execute(a, bytes, len);
    if (a.recheck) app_mqtt_request_ota(client);
#endif
    ota_emit(client, a);
}

static void ota_request_snapshot(esp_mqtt_client_handle_t client, bool initial)
{
    if (!s_ota_ready) return;
    uint32_t id = 0;
    app_mqtt_lock();
    if (s_mqtt.connected && app_mqtt_event_is_current(client, s_mqtt.client)) {
#if APP_TB_OTA_INSTALL
        /* Boot confirmation and rollback already have their own requery. */
        initial = initial && ota_tx_idle();
#endif
        s_ota_initial_left = initial ? OTA_INITIAL_RETRIES : 0;
        id = ota_reserve_query_locked(ota_now_ms());
    }
    app_mqtt_unlock();
    if (id) ota_enqueue_query(client, id);
}

static void app_mqtt_request_ota(esp_mqtt_client_handle_t client)
{
    ota_request_snapshot(client, false);
}

#if APP_TB_OTA_INSTALL
/* Only called from the MQTT task. Periodic QoS1 telemetry supplies a retry
 * clock even after a lost response. Never clear the journal on enqueue. */
static void ota_on_published(esp_mqtt_client_handle_t client, int mid)
{
    app_mqtt_lock();
    bool current = s_mqtt.connected && app_mqtt_event_is_current(client, s_mqtt.client);
    uint32_t now = ota_now_ms();
    bool awaiting = ota_dl_snapshot_pending(now);
    app_mqtt_unlock();
    if (!current || !app_mqtt_is_thingsboard_backend()) return;
    ota_tx_published(mid);
    ota_tx_cleanup();
    if (awaiting) return;
    if (s_ota_ready && ota_tx_requery(now)) {
        app_mqtt_request_ota(client);
        return;
    }
    const char *result = ota_tx_report(now);
    if (result) {
        int id = ota_state(client, result, !strcmp(result, "FAILED") ? "boot_not_confirmed" : NULL);
        if (id > 0) ota_tx_queued(id, now);
    }
}
#endif

/* The target diagnostic is independent of the hash-only download result.
 * The response body may contain unrelated attributes. Never publish it. */
static void app_mqtt_ota_response(esp_mqtt_client_handle_t client, uint32_t request,
                                  const cJSON *response)
{
    const esp_partition_t *slot = esp_ota_get_next_update_partition(NULL);
    const esp_app_desc_t *app = esp_app_get_description();
    app_ota_tb_target_t target;
    app_ota_tb_result_t result = app_ota_tb_parse(response, app ? app->version : NULL,
                                                   slot ? slot->size : 0, &target);
    app_mqtt_lock();
    uint32_t now = ota_now_ms();
    bool current = s_mqtt.connected && app_mqtt_event_is_current(client, s_mqtt.client)
                   && request == s_ota_request && ota_dl_snapshot_pending(now);
    ota_dl_action_t a = {0};
    if (current) {
        ota_reset_query_locked();
        bool download = result == OTA_TB_DIFFERENT;
#if APP_TB_OTA_INSTALL
        if (ota_tx_observe(result, &target)) download = false;
#endif
        a = ota_dl_assign(download ? &target : NULL, now);
    }
    app_mqtt_unlock();
    if (!current) return;
    const char *status = app_ota_tb_status(result);
#if APP_TB_OTA_INSTALL
    ota_tx_cleanup();
    a = ota_execute(a, NULL, 0);
#endif
    ESP_LOGI(TAG, "OTA metadata: %s version=%s size=%u", status, target.version,
             (unsigned)target.size);
    char report[176];
    /* status is a constant and version only accepts decimal digits and dots. */
    int n = snprintf(report, sizeof(report),
                     "{\"ota_target_status\":\"%s\",\"ota_target_version\":\"%s\",\"ota_target_bytes\":%u}",
                     status, target.version, (unsigned)target.size);
    if (n <= 0 || (size_t)n >= sizeof(report) ||
        esp_mqtt_client_enqueue(client, "v1/devices/me/telemetry", report, n, 1, 0, true) < 0) {
        ESP_LOGW(TAG, "OTA metadata report not queued");
    }
    ota_emit(client, a);
#if APP_TB_OTA_INSTALL
    if (a.reboot) app_reboot_schedule("tb_ota_reboot");
#endif
}

static void app_mqtt_request_binding(esp_mqtt_client_handle_t client)
{
    static const char query[] = "{\"sharedKeys\":\"app_device_uuid,app_api_host,app_api_port,"
                                "app_api_tls,app_device_name,app_binding_version"
#if APP_CLOUD_TEST
                                ",app_api_key"
#endif
                                "\"}";
    char topic[56];
#if APP_CLOUD_DEVICE
    app_cloud_wait_for_sync();
#endif
#if APP_CLOUD_TEST
    app_cloud_clear_grant();
#endif
    app_mqtt_lock();
    s_cloud_request = next_attr_id();
    app_mqtt_unlock();
    snprintf(topic, sizeof(topic), "v1/devices/me/attributes/request/%u", (unsigned)s_cloud_request);
    s_cloud_pending = esp_mqtt_client_enqueue(client, topic, query, sizeof(query) - 1,
                                              1, 0, true) >= 0;
    if (!s_cloud_pending) ESP_LOGW(TAG, "cloud binding request not queued");
}

static void app_mqtt_attributes_subscribed(esp_mqtt_client_handle_t client, int mid,
                                           const char *data, int len)
{

    bool granted = data && len == 1 && (uint8_t)data[0] <= 1;
    app_mqtt_lock();
    ota_dl_action_t a = ota_dl_ack(mid, granted, ota_now_ms());
    app_mqtt_unlock();
    ota_emit(client, a);
    if (s_cloud_subscription < 0 || mid != s_cloud_subscription) return;
    s_cloud_subscription = -1;
    /* One MQTT 3.1.1 filter at QoS 1. A rejected SUBACK also raises SUBSCRIBED. */
    s_ota_ready = granted;
    if (!s_ota_ready) {
        ESP_LOGW(TAG, "TB attribute response subscription rejected");
        return;
    }
    app_mqtt_request_binding(client);
    ota_request_snapshot(client, true);
}

static bool app_mqtt_binding_changed(const cJSON *root)
{
    static const char *const keys[] = {
        "app_device_uuid", "app_api_host", "app_api_port",
        "app_api_tls", "app_device_name", "app_binding_version",
#if APP_CLOUD_TEST
        "app_api_key",
#endif
    };
    for (size_t i = 0; i < sizeof(keys) / sizeof(keys[0]); ++i) {
        if (cJSON_GetObjectItemCaseSensitive(root, keys[i])) return true;
    }
    return false;
}

static char s_rx_payload[APP_JSON_BUFFER_SIZE + 1]; /* 4096 bytes + terminator */

static void app_mqtt_receive_data(esp_mqtt_event_handle_t event)
{
    app_mqtt_lock();
    uint32_t cloud_generation = s_cloud_generation;
    bool current = s_mqtt.connected && event != NULL &&
                   app_mqtt_event_is_current(event->client, s_mqtt.client);
    app_mqtt_unlock();
    if (!current) {
        return;
    }

    const app_mqtt_fragment_t part = {
        .topic = event->topic, .topic_len = event->topic_len,
        .data = event->data, .data_len = event->data_len,
        .offset = event->current_data_offset, .total = event->total_data_len,
        .msg_id = event->msg_id,
    };
    static data_pipe_input_t input;
    static bool retained;
    if (part.offset == 0 && part.topic_len > 0) {
        retained = event->retain;
        input = data_pipe_input_snapshot(DATA_PORT_MQTT);
    }
    /* The generic assembler rejects empty messages. Only a complete TB
     * firmware topic may carry a zero-byte terminator, never a fragment. */
    if (part.total == 0 && part.offset == 0 && part.data_len == 0 &&
        part.topic && part.topic_len > 0 && (size_t)part.topic_len < sizeof(s_rx.topic) &&
        app_mqtt_is_thingsboard_backend() && !memchr(part.topic, 0, part.topic_len)) {
        app_mqtt_rx_reset(&s_rx);
        memcpy(s_rx.topic, part.topic, part.topic_len);
        s_rx.topic[part.topic_len] = 0;
        if (!retained && !strncmp(s_rx.topic, "v2/fw/", 6))
            ota_receive(event->client, s_rx.topic, NULL, 0);
        return;
    }
    app_mqtt_rx_result_t result = app_mqtt_rx_push(&s_rx, &part, s_rx_payload,
                                                   sizeof(s_rx_payload));
    if (result == APP_MQTT_RX_DROP) {
        if (part.offset == 0) {
            ESP_LOGW(TAG, "MQTT RX rejected: total=%d topic_len=%d",
                     part.total, part.topic_len);
        }
        return;
    }
    if (result != APP_MQTT_RX_COMPLETE) {
        return;
    }

    switch (app_mqtt_rx_route(s_rx.topic, app_mqtt_is_thingsboard_backend(),
                              s_data_down_topic)) {
    case APP_MQTT_ROUTE_ATTRIBUTES: {
        if (retained) {
            break;
        }
        cJSON *root = cJSON_ParseWithLength(s_rx_payload, part.total);
        app_mqtt_apply_shared_attrs(root, input);
        /* Live updates may include only one key. Fetch a coherent group. */
        bool refresh = cloud_generation && app_mqtt_binding_changed(root);
        bool firmware = app_ota_tb_changed(root);
        cJSON_Delete(root);
        if (refresh) app_mqtt_request_binding(event->client);
        if (firmware) app_mqtt_request_ota(event->client);
        break;
    }
    case APP_MQTT_ROUTE_BINDING: {
        if (retained) break;
        char expected[56];
        app_mqtt_lock();
        uint32_t request = s_ota_request;
        app_mqtt_unlock();
        if (request) {
            snprintf(expected, sizeof(expected), APP_MQTT_BINDING_RESPONSE "%u", (unsigned)request);
            if (!strcmp(s_rx.topic, expected)) {
                cJSON *response = cJSON_ParseWithLengthOpts(s_rx_payload, part.total + 1, NULL, true);
                app_mqtt_ota_response(event->client, request, response);
                cJSON_Delete(response);
                break;
            }
        }
        if (!s_cloud_pending || !cloud_generation) break;
        snprintf(expected, sizeof(expected), APP_MQTT_BINDING_RESPONSE "%u", (unsigned)s_cloud_request);
        if (strcmp(s_rx.topic, expected)) break;
        s_cloud_pending = false;
        cJSON *root = cJSON_ParseWithLengthOpts(s_rx_payload, part.total + 1, NULL, true);
        app_cloud_accept(cloud_generation, root);
        cJSON_Delete(root);
        break;
    }
    case APP_MQTT_ROUTE_DATA:
        (void)data_pipe_feed_at(DATA_PORT_MQTT, (const uint8_t *)s_rx_payload, part.total, input);
        break;
    case APP_MQTT_ROUTE_RPC:
        app_mqtt_apply_command(s_rx.topic, s_rx_payload, part.total);
        break;
    case APP_MQTT_ROUTE_IGNORE:
        if (!retained && app_mqtt_is_thingsboard_backend() && !strncmp(s_rx.topic, "v2/fw/", 6))
            ota_receive(event->client, s_rx.topic, s_rx_payload, (size_t)part.total);
        break;
    }
}

static void app_mqtt_event_handler(void *handler_args, esp_event_base_t base, int32_t event_id, void *event_data)
{
    esp_mqtt_event_handle_t event = event_data;

    (void)handler_args;
    (void)base;

    switch ((esp_mqtt_event_id_t)event_id) {
    case MQTT_EVENT_CONNECTED: {
        bool is_current_client;

        app_mqtt_lock();
        is_current_client = app_mqtt_event_is_current(
            event != NULL ? (const void *)event->client : NULL,
            (const void *)s_mqtt.client);
        if (is_current_client) {
            app_mqtt_rx_reset(&s_rx);
            s_mqtt_connecting = false;
            atomic_fetch_add(&s_dp_session, 1);
            ota_reset_query_locked();
            s_mqtt.connected = true;
            s_mqtt.fatal_error = false;
            /* DEF-NET-001 会话归属:CONNACK 属于此刻的链路,打上代次;
             * 事件在 esp-mqtt 任务上下文,读 gen 只走 wifi 的 runtime 锁;
             * 此处形成既有 M→W 锁序(app_wifi_link_generation 内部取 W),
             * 不是对 s_wifi 字段的无锁读取(字段读取统一走 app_mqtt_wifi_snapshot)。 */
            s_mqtt.connected_gen = app_wifi_link_generation();
            app_copy_string(s_mqtt.last_error, sizeof(s_mqtt.last_error), "");
        }
        app_mqtt_unlock();
        if (!is_current_client) {
            ESP_LOGW(TAG, "MQTT_EVENT_CONNECTED (stale client, ignored)");
            break;
        }
        s_restart_backoff_step = 0;   /* 连上即复位退避 */
        s_ota_ready = false;
        s_cloud_pending = false;
        s_cloud_subscription = -1;
        esp_mqtt_client_subscribe(event->client, app_mqtt_rpc_topic(), 1);
        if (app_mqtt_is_thingsboard_backend()) {
            /* 方案 A:下行 = TB shared attributes 更新(同时解锁"属性即配置"通道) */
            int live = esp_mqtt_client_subscribe(event->client, "v1/devices/me/attributes", 1);
            int chunks = esp_mqtt_client_subscribe(event->client, OTA_DL_RESPONSE, 1);
            int errors = esp_mqtt_client_subscribe(event->client, OTA_DL_ERROR, 1);
            app_mqtt_lock();
            ota_dl_subscriptions(live, chunks, errors);
            app_mqtt_unlock();
            s_cloud_subscription = esp_mqtt_client_subscribe(event->client,
                                                             APP_MQTT_BINDING_RESPONSE "+", 1);
            if (s_cloud_subscription < 0) ESP_LOGW(TAG, "cloud binding subscribe failed");
        } else {
            esp_mqtt_client_subscribe(event->client, "iothub/attributes/response/+", 1);
            if (s_data_down_topic[0] != '\0') {
                esp_mqtt_client_subscribe(event->client, s_data_down_topic, 1);
            }
        }
        app_mqtt_publish_attributes();
        app_mqtt_publish_state();
        ESP_LOGI(TAG, "MQTT connected: requested RPC and live data subscriptions");
        app_mqtt_schedule_boost();
        break;
    }
    case MQTT_EVENT_DISCONNECTED: {
        bool is_current_client;

        app_mqtt_lock();
        /* 重连流程会先把 s_mqtt.client 置 NULL 再 stop/destroy 旧客户端；
         * 旧客户端随后补发的 DISCONNECTED 不能再次触发 restart，否则
         * "stop 旧客户端 -> 收旧事件 -> 调度重连 -> 再 stop" 会形成自激循环。 */
        is_current_client = app_mqtt_event_is_current(
            event != NULL ? (const void *)event->client : NULL,
            (const void *)s_mqtt.client);
        if (is_current_client) {
            app_mqtt_rx_reset(&s_rx);
            s_mqtt_connecting = false;
            s_mqtt.connected = false;
            ota_reset_query_locked();
            ota_dl_disconnect();
            s_ota_ready = false;
            app_copy_string(s_mqtt.last_error, sizeof(s_mqtt.last_error), "disconnected");
        }
        app_mqtt_unlock();
        ESP_LOGW(TAG, "MQTT_EVENT_DISCONNECTED%s",
                 is_current_client ? "" : " (stale client, ignored)");
        /* 已关闭客户端内建自动重连 → 由应用层按退避重连。
         * 仅在 STA 仍有 IP 时才调度:STA 掉线的情况由 WIFI_EVENT 处理器统一处理,
         * 避免"网络已断还在猛重连"的风暴。 */
        if (is_current_client) {
#if APP_CLOUD_DEVICE
            app_cloud_wait_for_sync();
#endif
#if APP_CLOUD_TEST
            app_cloud_clear_grant();
#endif
            /* R4：仅在当前客户端事件上取 W 快照；stale 事件不触碰 Wi-Fi 锁 */
            app_mqtt_wifi_snap_t wifi;
            app_mqtt_wifi_snapshot(&wifi);
            if (wifi.sta_has_ip) {
                (void)app_mqtt_schedule_restart();
            }
        }
        break;
    }
    case MQTT_EVENT_PUBLISHED:
        app_mqtt_ack_gate_on_published(event->msg_id);
#if APP_TB_OTA_INSTALL
        ota_on_published(event->client, event->msg_id);
#endif
        app_mqtt_lock();
        s_mqtt.last_msg_id = event->msg_id;
        ESP_LOGI(TAG, "MQTT_EVENT_PUBLISHED: broker ACK msg_id=%d total_published=%u dp_enq_bytes=%u dp_fail_bytes=%u",
                 event->msg_id, (unsigned)s_mqtt.publish_count, atomic_load(&s_dp_enqueued_bytes),
                 atomic_load(&s_dp_flush_fail_bytes));
        app_mqtt_unlock();
        break;
    case MQTT_EVENT_DATA:
        app_mqtt_receive_data(event);
        break;
    case MQTT_EVENT_SUBSCRIBED: {
        ESP_LOGI(TAG, "MQTT_EVENT_SUBSCRIBED: msg_id=%d", event->msg_id);
        app_mqtt_lock();
        bool current = s_mqtt.connected && app_mqtt_event_is_current(event->client, s_mqtt.client);
        app_mqtt_unlock();
        if (current && app_mqtt_is_thingsboard_backend()) {
            app_mqtt_attributes_subscribed(event->client, event->msg_id, event->data, event->data_len);
        }
        break;
    }
    case MQTT_EVENT_UNSUBSCRIBED:
        ESP_LOGI(TAG, "MQTT_EVENT_UNSUBSCRIBED: msg_id=%d", event->msg_id);
        break;
    case MQTT_EVENT_ERROR: {
        bool is_current_client;
        bool has_handle = (event != NULL && event->error_handle != NULL);
        app_mqtt_error_fields_t fields = {0};
        app_mqtt_error_class_t cls;
        uint32_t gen = 0;

        if (has_handle) {
            fields.error_type = app_mqtt_map_error_type(event->error_handle->error_type);
            fields.connect_return_code = (int)event->error_handle->connect_return_code;
            fields.tls_last_esp_err = (int)event->error_handle->esp_tls_last_esp_err;
            fields.tls_stack_err = event->error_handle->esp_tls_stack_err;
            fields.tls_cert_verify_flags = event->error_handle->esp_tls_cert_verify_flags;
            fields.sock_errno = event->error_handle->esp_transport_sock_errno;
        }
        cls = app_mqtt_classify_error(has_handle ? &fields : NULL);

        app_mqtt_lock();
        is_current_client = app_mqtt_event_is_current(
            event != NULL ? (const void *)event->client : NULL,
            (const void *)s_mqtt.client);
        if (is_current_client) {
            s_mqtt_connecting = false;
            s_mqtt.connected = false;
            ota_reset_query_locked();
            ota_dl_disconnect();
            /* 1.3-43:认证被拒/标识被拒属致命错误(换 token 前重连必失败),
             * 置位后自动重连停止,避免对 broker 无限 CONNECT;配置变更会清位 */
            if (has_handle &&
                event->error_handle->error_type == MQTT_ERROR_TYPE_CONNECTION_REFUSED &&
                (event->error_handle->connect_return_code == 2 ||
                 event->error_handle->connect_return_code == 4 ||
                 event->error_handle->connect_return_code == 5)) {
                s_mqtt.fatal_error = true;
            }
            if (has_handle) {
                snprintf(s_mqtt.last_error, sizeof(s_mqtt.last_error),
                         "mqtt_%s t=%d tls=%d sock=%d",
                         app_mqtt_error_class_name(cls),
                         (int)event->error_handle->error_type,
                         fields.tls_last_esp_err, fields.sock_errno);
            } else {
                snprintf(s_mqtt.last_error, sizeof(s_mqtt.last_error),
                         "event_error_%ld", (long)event_id);
            }
            gen = s_mqtt.connected_gen;
        }
        app_mqtt_unlock();

        if (!is_current_client) {
            ESP_LOGW(TAG, "MQTT_EVENT_ERROR (stale client, ignored) type=%d conn_rc=%d",
                     has_handle ? (int)event->error_handle->error_type : -1,
                     has_handle ? (int)event->error_handle->connect_return_code : -1);
            break;
        }
        ESP_LOGE(TAG,
                 "MQTT_EVENT_ERROR current=1 type=%d conn_rc=%d tls_last=%d tls_stack=%d "
                 "tls_flags=%d sock_errno=%d gen=%u class=%s",
                 has_handle ? (int)event->error_handle->error_type : -1,
                 has_handle ? (int)event->error_handle->connect_return_code : -1,
                 fields.tls_last_esp_err, fields.tls_stack_err,
                 fields.tls_cert_verify_flags, fields.sock_errno,
                 (unsigned)gen, app_mqtt_error_class_name(cls));
        break;
    }
    default:
        ESP_LOGD(TAG, "MQTT event id=%ld", (long)event_id);
        break;
    }
}

/* 等待任务确认退出:任务收到停止位后会清位、自清句柄再删除自己,
 * 这里轮询停止位被清即认为该任务已不再触碰 client。 */
static bool app_mqtt_wait_task_exit(EventBits_t stop_bit, TickType_t timeout_ticks)
{
    TickType_t deadline = xTaskGetTickCount() + timeout_ticks;

    while ((xEventGroupGetBits(s_mqtt.stop_events) & stop_bit) != 0) {
        if ((int32_t)(xTaskGetTickCount() - deadline) >= 0) {
            return false;
        }
        vTaskDelay(pdMS_TO_TICKS(20));
    }
    return true;
}

/* 停止客户端并回收 telemetry/boost 任务(不含 restart 任务,供 apply_config 重建流程使用,
 * 避免重启流程等待自己)。所有任务确认退出后才销毁 client;若任务超时未退出,
 * 则只停不销毁(有界泄漏一个 client),避免其仍持有 client 指针造成悬空引用。 */
static void app_mqtt_stop_clients(void)
{
    esp_mqtt_client_handle_t client_to_destroy = NULL;
    TaskHandle_t boost_task_to_notify = NULL;
    bool has_telemetry;
    bool has_boost;
    bool tasks_exited = true;

    app_mqtt_ensure_runtime_init();

    app_mqtt_lock();
    has_telemetry = (s_mqtt.telemetry_task != NULL);
    has_boost = (s_mqtt.boost_task != NULL);
    if (has_telemetry) {
        xEventGroupSetBits(s_mqtt.stop_events, MQTT_STOP_EVENT_TELEMETRY);
    }
    if (has_boost) {
        boost_task_to_notify = (TaskHandle_t)s_mqtt.boost_task;
        xEventGroupSetBits(s_mqtt.stop_events, MQTT_STOP_EVENT_BOOST);
    }
    client_to_destroy = s_mqtt.client;
    ota_reset_query_locked();
    ota_dl_disconnect();
    s_mqtt.client = NULL;
    s_mqtt.connected = false;
    s_mqtt.connected_gen = 0;   /* 会话消亡即归属作废(DEF-NET-001) */
    s_mqtt_connecting = false;
    app_mqtt_unlock();
#if APP_CLOUD_DEVICE
    app_cloud_wait_for_sync();
#endif
#if APP_CLOUD_TEST
    app_cloud_clear_grant();
#endif

    if (boost_task_to_notify != NULL) {
        xTaskNotifyGive(boost_task_to_notify);
    }
    if (has_telemetry) {
        tasks_exited &= app_mqtt_wait_task_exit(MQTT_STOP_EVENT_TELEMETRY, pdMS_TO_TICKS(12000));
    }
    if (has_boost) {
        tasks_exited &= app_mqtt_wait_task_exit(MQTT_STOP_EVENT_BOOST, pdMS_TO_TICKS(4000));
    }

    if (client_to_destroy == NULL) {
        return;
    }
    if (!tasks_exited) {
        ESP_LOGE(TAG, "mqtt tasks did not exit in time, skip client destroy (one client leaked)");
        esp_mqtt_client_stop(client_to_destroy);
        return;
    }
    /* 1.3-53:等所有 client 借用归还后再销毁 —— data_pipe/diag 等在途使用
     * 会解引用已释放句柄(板上 coredump:enqueue+64 LoadProhibited)。
     * s_mqtt.client 已置 NULL,不会再新增借用;在途借用都是短操作,轮询有界。 */
    for (;;) {
        int users;

        app_mqtt_lock();
        users = s_mqtt_client_users;
        app_mqtt_unlock();
        if (users == 0) {
            break;
        }
        vTaskDelay(pdMS_TO_TICKS(5));
    }
    esp_mqtt_client_stop(client_to_destroy);
    esp_mqtt_client_destroy(client_to_destroy);
}

void app_mqtt_stop(void)
{
    TaskHandle_t restart_task_to_notify = NULL;
    bool has_restart;

    app_mqtt_ensure_runtime_init();

    app_mqtt_lock();
    has_restart = (s_mqtt.restart_task != NULL);
    if (has_restart) {
        restart_task_to_notify = (TaskHandle_t)s_mqtt.restart_task;
        xEventGroupSetBits(s_mqtt.stop_events, MQTT_STOP_EVENT_RESTART);
    }
    app_mqtt_unlock();
    if (restart_task_to_notify != NULL) {
        xTaskNotifyGive(restart_task_to_notify);
        app_mqtt_wait_task_exit(MQTT_STOP_EVENT_RESTART, pdMS_TO_TICKS(4000));
    }

    app_mqtt_stop_clients();
}

static void app_mqtt_telemetry_task(void *arg);

/* telemetry 任务是常驻单例,被 stop 流程退出后由本函数补建:
 * 启动时和每次 apply_config 成功后调用,保证断线重连后周期遥测不消失。 */
static bool app_mqtt_ensure_telemetry_task(void)
{
    BaseType_t rt;
    TaskHandle_t handle = NULL;

    app_mqtt_ensure_runtime_init();
    app_mqtt_lock();
    if (s_mqtt.telemetry_task != NULL) {
        app_mqtt_unlock();
        return true;
    }
    app_mqtt_unlock();

    xEventGroupClearBits(s_mqtt.stop_events, MQTT_STOP_EVENT_TELEMETRY);
    rt = xTaskCreate(app_mqtt_telemetry_task, "mqtt_telemetry", 3072, NULL, 5, &handle);
    if (rt != pdPASS) {
        ESP_LOGW(TAG, "Failed to create mqtt_telemetry task");
        app_copy_string(s_mqtt.last_error, sizeof(s_mqtt.last_error), "telemetry_task_failed");
        return false;
    }
    app_mqtt_lock();
    if (s_mqtt.telemetry_task == NULL) {
        s_mqtt.telemetry_task = handle;
    }
    app_mqtt_unlock();
    return true;
}

esp_err_t app_mqtt_apply_config(void)
{
    esp_mqtt_client_config_t mqtt_cfg = {0};
    const char *will_payload = "{\"online\":false}";
    esp_mqtt_client_handle_t new_client = NULL;
    bool is_tb_backend;
    esp_err_t err;
    app_mqtt_cfg_snap_t cfg;
    app_mqtt_wifi_snap_t wifi;

    app_mqtt_ensure_runtime_init();
    app_mqtt_stop_clients();

    /* CMD-15 R1：停旧客户端之后、使用之前取配置快照；C 仅覆盖字段复制，
     * 不含 stop/init/JSON 等阻塞操作。 */
    app_mqtt_cfg_snapshot(&cfg);
    /* CMD-15 R4：wifi 快照在 C 释放之后单独取得——C/W 顺序取用、不嵌套；
     * 两者不保证同一时刻，本处只要求各自字段受对应锁保护。 */
    app_mqtt_wifi_snapshot(&wifi);
    is_tb_backend = strcmp(cfg.backend, "tb_cloud") == 0 ||
                    strcmp(cfg.backend, "tb_selfhost") == 0;
    atomic_store(&s_backend_is_tb, is_tb_backend);

    if (strlen(cfg.host) == 0 || cfg.port == 0) {
        app_copy_string(s_mqtt.last_error, sizeof(s_mqtt.last_error), "mqtt_not_configured");
        return ESP_OK;
    }
    if (!app_network_mode_has_sta(cfg.net_mode) || !wifi.sta_has_ip) {
        app_copy_string(s_mqtt.last_error, sizeof(s_mqtt.last_error), "waiting_sta_ip");
        return ESP_OK;
    }

    app_mqtt_build_uri(&cfg);
    app_mqtt_build_client_id();
    app_mqtt_build_data_topics();
    /* 发送任务常驻，创建失败时不能接受无人消费的数据。下次启动重试。 */
    app_mqtt_ensure_dp_flush_task();
    if (s_dp_sender) {
        data_pipe_register_port(DATA_PORT_MQTT, app_mqtt_dataplane_write, s_dp_sender);
    }

    mqtt_cfg.broker.address.uri = s_mqtt.uri;
    /* keepalive 15→45s(减少 PINGREQ 与"无响应断连"概率,
     * 仍在 ThingsBoard 默认 60s 限制内);重连改由**应用层 mqtt_restart 任务**承担 ——
     * 关掉客户端内建的固定 5s 自动重连,改为**指数退避**(200ms→1→2→4→8→16→30s,
     * 连上即复位),避免 broker 不可达时的重连风暴占 socket/堆 */
    mqtt_cfg.session.keepalive = 45;
    /* 堆口径收紧(2026-10-15):BLE + 连接态 MQTT + 数据流三样常驻把 free 压到 ~2-7KB,
     * 页面/小接口随机失败。收 outbox 与任务栈:buffer 1024→512、out_size 512→256、
     * 共回收 ~768B 常驻;数据面另有 outbox 背压水线兜底。 */
    mqtt_cfg.buffer.size = 512;
    /* 1.3-76:数据面聚合 256B 后 TB JSON 约 354B,out_size=256 装不下会导致
     * 发送失败/客户端反复重连;恢复到 512(代价仅 +256B)。 */
    mqtt_cfg.buffer.out_size = 512;
    /* 1.3-76:官方 esp-mqtt 的 outbox.limit 是字节预算;给 QoS1 遥测/属性
     * 留 8KB;数据面 QoS1 仍走字节阈值(4KB),暂满时保留未提交块并有界等待。 */
    mqtt_cfg.outbox.limit = 8192;
    /* 1.3-43:非 TLS 任务栈 6144→4096,省 2KB 常驻堆(文章建议 4096;
     * TLS 保持 6144,mbedtls 握手栈需求)。此前曾随快路径实验一并回退,
     * 现按官方建议单独恢复。 */
    mqtt_cfg.task.stack_size = cfg.use_tls ? 6144 : 4096;
#if APP_TB_OTA_INSTALL
    /* Headroom for IDF app validation and flash readback in MQTT context. */
    if (is_tb_backend) mqtt_cfg.task.stack_size = 7168;
#endif
    mqtt_cfg.session.disable_clean_session = false;
    mqtt_cfg.network.timeout_ms = 5000;
    /* ESP-MQTT 的 QUEUED 消息从入队时计时，默认 1 s 读轮询就可能耗尽
     * 默认 1 s 重投窗口。给排队和 PUBACK 留出时间，仍保留 QoS1 重投。 */
    mqtt_cfg.session.message_retransmit_timeout = mqtt_cfg.network.timeout_ms;
    mqtt_cfg.network.reconnect_timeout_ms = 5000;   /* 已由 disable_auto_reconnect 接管,保留仅为兼容 */
    mqtt_cfg.network.disable_auto_reconnect = true;
    mqtt_cfg.credentials.client_id = s_mqtt.client_id;
    if (cfg.use_tls) {
        mqtt_cfg.broker.verification.crt_bundle_attach = esp_crt_bundle_attach;
    }
    /* 静态副本：不把 s_config.token 的地址交给 esp-mqtt（R5 未验证其拷贝语义） */
    app_copy_string(s_token_snap, sizeof(s_token_snap), cfg.token);
    if (s_token_snap[0] != '\0') {
        mqtt_cfg.credentials.username = s_token_snap;
    }

    if (is_tb_backend) {
        mqtt_cfg.session.last_will.topic = "v1/devices/me/attributes";
        mqtt_cfg.session.last_will.msg = will_payload;
        mqtt_cfg.session.last_will.msg_len = strlen(will_payload);
        mqtt_cfg.session.last_will.qos = 1;
        mqtt_cfg.session.last_will.retain = 0;
    }

    ESP_LOGI(TAG, "Starting MQTT: uri=%s, client_id=%s, token_len=%u, tls=%s, will=%s",
             s_mqtt.uri, s_mqtt.client_id, (unsigned)strlen(cfg.token),
             cfg.use_tls ? "yes" : "no",
             is_tb_backend ? "v1/devices/me/attributes" : "none");

    s_mqtt_connecting = true;
    new_client = esp_mqtt_client_init(&mqtt_cfg);
    if (new_client == NULL) {
        app_copy_string(s_mqtt.last_error, sizeof(s_mqtt.last_error), "mqtt_init_failed");
        return ESP_FAIL;
    }

    app_mqtt_lock();
    s_cloud_generation = is_tb_backend ? cfg.cloud_generation : 0;
    s_mqtt.client = new_client;
    app_mqtt_unlock();

    esp_mqtt_client_register_event(new_client, ESP_EVENT_ANY_ID, app_mqtt_event_handler, NULL);
    err = esp_mqtt_client_start(new_client);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "mqtt start failed: %s", esp_err_to_name(err));
        app_mqtt_lock();
        if (s_mqtt.client == new_client) {
            s_mqtt.client = NULL;
        }
        s_mqtt.connected = false;
        app_mqtt_unlock();
        esp_mqtt_client_destroy(new_client);
        app_copy_string(s_mqtt.last_error, sizeof(s_mqtt.last_error), "mqtt_start_failed");
        return err;
    }
    app_copy_string(s_mqtt.last_error, sizeof(s_mqtt.last_error), "connecting");
    app_mqtt_ensure_telemetry_task();
    return ESP_OK;
}

static void app_mqtt_restart_task_fn(void *arg)
{
    (void)arg;
    for (;;) {
        BaseType_t notified;
        EventBits_t stop_bits;
        notified = xTaskNotifyWaitIndexed(0, 0, ULONG_MAX, NULL, portMAX_DELAY);
        if (notified != pdPASS) {
            continue;
        }
        stop_bits = xEventGroupGetBits(s_mqtt.stop_events);
        if ((stop_bits & MQTT_STOP_EVENT_RESTART) != 0) {
            ESP_LOGI(TAG, "Restart task exiting on stop event");
            xEventGroupClearBits(s_mqtt.stop_events, MQTT_STOP_EVENT_RESTART);
            app_mqtt_lock();
            s_mqtt.restart_task = NULL;
            /* 任务退出即丢弃未消费的意图,避免旧 POKE 影响下一次重建。 */
            s_restart_intent = APP_MQTT_RESTART_INTENT_NONE;
            s_restart_pending_intent = APP_MQTT_RESTART_INTENT_NONE;
            s_restart_poke_queued = false;
            s_restart_pending_poke_queued = false;
            app_mqtt_unlock();
            vTaskDelete(NULL);
            return;
        }
        /* 1.3-43:致命错误(认证被拒)期间不再自动重连,等待下一次"配置变更"
         * 触发的重启(变更路径先清位再调度,见 config_apply)。 */
        if (s_mqtt.fatal_error) {
            ESP_LOGW(TAG, "mqtt fatal error: auto reconnect paused (waiting config change)");
            continue;
        }
        /* 指数退避:连上后 step 复位为 0 → 配置变更类重启仅等 200ms;
         * 连续失败则 1s→2→4→8→16→30s,避免"断网/ broker 不可达"时的重连风暴。
         * DEF-NET-001 F1(2026-11-07):整段 vTaskDelay 期间 poke(归零)与 stop 位都
         * 感知不到 —— churn 后高退避档(20/30s)会吞掉 netcheck 的验证窗口。
         * 改为 ≤1s 分片:每片检查 poke(step 归零即出)与 stop 位。 */
        {
            int remain_ms = app_mqtt_backoff_delay_ms(s_restart_backoff_step);

            while (remain_ms > 0 && s_restart_backoff_step > 0) {
                int slice = remain_ms > 1000 ? 1000 : remain_ms;

                vTaskDelay(pdMS_TO_TICKS(slice));
                remain_ms -= slice;
                stop_bits = xEventGroupGetBits(s_mqtt.stop_events);
                if ((stop_bits & MQTT_STOP_EVENT_RESTART) != 0) {
                    break;
                }
            }
        }
        if (s_restart_backoff_step < APP_MQTT_BACKOFF_MAX_STEP) {
            s_restart_backoff_step++;
        }
        stop_bits = xEventGroupGetBits(s_mqtt.stop_events);
        if ((stop_bits & MQTT_STOP_EVENT_RESTART) != 0) {
            ESP_LOGI(TAG, "Restart task exiting on stop event");
            xEventGroupClearBits(s_mqtt.stop_events, MQTT_STOP_EVENT_RESTART);
            app_mqtt_lock();
            s_mqtt.restart_task = NULL;
            /* 任务退出即丢弃未消费的意图,避免旧 POKE 影响下一次重建。 */
            s_restart_intent = APP_MQTT_RESTART_INTENT_NONE;
            s_restart_pending_intent = APP_MQTT_RESTART_INTENT_NONE;
            s_restart_poke_queued = false;
            s_restart_pending_poke_queued = false;
            app_mqtt_unlock();
            vTaskDelete(NULL);
            return;
        }
        {
            bool deferred;

            /* Atomic fast-path: observe deferred and register pending in the
             * same lock.  Otherwise defer_end could clear deferred and see
             * pending=false between our check and the pending write, leaving
             * a pending restart with no notification. */
            app_mqtt_lock();
            deferred = s_restart_deferred;
            if (deferred) {
                s_restart_pending = true;
                if (s_restart_intent > s_restart_pending_intent) {
                    s_restart_pending_intent = s_restart_intent;
                }
                if (s_restart_poke_queued) {
                    s_restart_pending_poke_queued = true;
                }
            }
            app_mqtt_unlock();
            if (deferred) {
                ESP_LOGI(TAG, "restart attempt deferred/merged");
                continue;
            }
        }
        /* 1.3-44:内存深紧张时推迟连接尝试 —— esp-mqtt 建客户端 + TCP + 订阅
         * 一次要吃掉 ~6KB 堆;在 largest 已跌破页面发送门槛时硬连,会把水位
         * 砸穿并让页面/数据面连锁失败。有界等待(≤5s):水位恢复即走;持续
         * 紧张也只是"晚 5s 重试",由退避节奏兜底(不是无界阻塞)。 */
        {
            int guard;

            for (guard = 0; guard < 25 && app_mem_level() == APP_MEM_CRITICAL; guard++) {
                vTaskDelay(pdMS_TO_TICKS(200));
            }
            if (guard > 0) {
                ESP_LOGW(TAG, "mqtt restart deferred %dms (heap critical)", guard * 200);
            }
        }
        /* DEF-MQTT-001:重启会拆掉 TCP,QoS1 受理回包若未 ACK 必丢 —— 执行点前有界等待 */
        app_mqtt_wait_resp_ack_gate();
        ESP_LOGW(TAG, "mqtt restart attempt (backoff step %u)", (unsigned)s_restart_backoff_step);
        /* Commit point: re-check defer and claim active under one lock.
         * A tryconnect that called defer_begin after the earlier check must
         * prevent this rebuild; if active was claimed first, defer_begin
         * returns busy.  These two states must never both be held. */
        app_mqtt_lock();
        if (s_restart_deferred) {
            s_restart_pending = true;
            if (s_restart_intent > s_restart_pending_intent) {
                s_restart_pending_intent = s_restart_intent;
            }
            if (s_restart_poke_queued) {
                s_restart_pending_poke_queued = true;
            }
            app_mqtt_unlock();
            ESP_LOGI(TAG, "restart attempt deferred at commit/merged");
            continue;
        }
        /* Poke 过时判定:netcheck 的 poke 在宽限期后排队,若 commit 前
         * MQTT 已连上,重建只会拆掉刚恢复的链路(2026-12-13 设备实测
         * 约 1.1s 多余断连)。意图保留,使同一请求的重复通知继续跳过;
         * 断链(connected=false)或 ENSURE/FORCED 升级后自然放行。
         * FORCED(配置变更)永不在此跳过。 */
        if (s_mqtt.connected && s_restart_poke_queued &&
            s_restart_intent < APP_MQTT_RESTART_INTENT_ENSURE) {
            s_restart_backoff_step = 0;
            app_mqtt_unlock();
            ESP_LOGI(TAG, "restart skipped: poke target already connected");
            continue;
        }
        s_restart_intent = APP_MQTT_RESTART_INTENT_NONE;
        s_restart_active = true;
        app_mqtt_unlock();
        if (app_mqtt_apply_config() != ESP_OK) {
            ESP_LOGE(TAG, "MQTT apply config failed");
        }
        app_mqtt_lock();
        s_restart_active = false;
        app_mqtt_unlock();
    }
}

static bool app_mqtt_schedule_restart_intent(app_mqtt_restart_intent_t intent,
                                             bool poke_queued)
{
    TaskHandle_t h = NULL;
    BaseType_t rt;

    app_mqtt_ensure_runtime_init();
    /* Keep check/create/register in one critical section: two concurrent
     * schedulers must not both pass the NULL-handle check and create workers.
     * The worker blocks on its notification until after registration. */
    app_mqtt_lock();
    if (intent > s_restart_intent) {
        s_restart_intent = intent;
    }
    if (poke_queued) {
        s_restart_poke_queued = true;
    }
    if (s_restart_deferred) {
        s_restart_pending = true;
        if (intent > s_restart_pending_intent) {
            s_restart_pending_intent = intent;
        }
        if (poke_queued) {
            s_restart_pending_poke_queued = true;
        }
        app_mqtt_unlock();
        ESP_LOGI(TAG, "restart request deferred/merged");
        return true;
    }
    h = (TaskHandle_t)s_mqtt.restart_task;
    if (h != NULL) {
        app_mqtt_unlock();
        xTaskNotifyGive(h);
        return true;
    }
    xEventGroupClearBits(s_mqtt.stop_events, MQTT_STOP_EVENT_RESTART);
    rt = xTaskCreate(app_mqtt_restart_task_fn, "mqtt_restart", 3072, NULL, 5, &h);
    if (rt != pdPASS) {
        app_copy_string(s_mqtt.last_error, sizeof(s_mqtt.last_error), "restart_task_failed");
        app_mqtt_unlock();
        ESP_LOGE(TAG, "Failed to create mqtt_restart task");
        return false;
    }
    s_mqtt.restart_task = h;
    app_mqtt_unlock();
    xTaskNotifyGive(h);
    return true;
}

bool app_mqtt_schedule_restart(void)
{
    return app_mqtt_schedule_restart_intent(APP_MQTT_RESTART_INTENT_ENSURE, false);
}

bool app_mqtt_schedule_restart_forced(void)
{
    return app_mqtt_schedule_restart_intent(APP_MQTT_RESTART_INTENT_FORCED, false);
}

void app_mqtt_restart_task(void *arg)
{
    (void)arg;
    app_mqtt_schedule_restart();
}

void app_mqtt_poke_restart(void)
{
    /* DEF-NET-001(netcheck P2-3 修订):高退避档(20/30s)下 pending restart
     * 会等完整档,netcheck 的验证窗口必超时 —— 归零后再拉起。
     * 写者纪律:step 归零点 = CONNECTED(明确成功)与本函数(明确要求),
     * 均在 mqtt.c 内;单写者假设按此口径维持。
     * POKE 意图允许 commit 点在"已连接"时跳过该请求(C15-2 poke-only 取消)。 */
    s_restart_backoff_step = 0;
    (void)app_mqtt_schedule_restart_intent(APP_MQTT_RESTART_INTENT_POKE, true);
}

void app_mqtt_on_io_change(void)
{
    if (s_mqtt.stop_events != NULL) {
        xEventGroupSetBits(s_mqtt.stop_events, MQTT_IO_EVENT);
    }
}

static void app_mqtt_telemetry_task(void *arg)
{
    EventBits_t bits;
    TickType_t wait_ticks = pdMS_TO_TICKS(10000);

    (void)arg;
    for (;;) {
        bits = xEventGroupWaitBits(s_mqtt.stop_events,
                                   MQTT_STOP_EVENT_TELEMETRY | MQTT_IO_EVENT,
                                   pdFALSE, pdFALSE, wait_ticks);
        if ((bits & MQTT_STOP_EVENT_TELEMETRY) != 0) {
            ESP_LOGI(TAG, "Telemetry task exiting on stop request");
            xEventGroupClearBits(s_mqtt.stop_events, MQTT_STOP_EVENT_TELEMETRY);
            app_mqtt_lock();
            s_mqtt.telemetry_task = NULL;
            app_mqtt_unlock();
            vTaskDelete(NULL);
            return;
        }
        ota_tick(); /* independent of low-priority telemetry shedding */
        /* 1.3-89:页面发送/outbox 积压时只延后可合并的 state/attributes;
         * 保留 IO 事件,页面结束后补发最新值。RPC 响应不经过本任务。 */
        if (app_mqtt_low_prio_defer()) {
            app_mqtt_on_io_change();
            vTaskDelay(pdMS_TO_TICKS(500));
            continue;
        }
        /* 1.3-44:内存深紧张时本拍遥测让路 —— 发布路径(cJSON + outbox +
         * TCP 发送缓冲)是低堆期最容易失败并把压力放大的一环;跳过本拍
         * 不影响连接本体(心跳由 MQTT 客户端自己维持),水位恢复后下个
         * 周期照常。让路计数经 app_mqtt_tele_shed_count() 暴露给 diag。 */
        if ((bits & MQTT_IO_EVENT) != 0) {
            xEventGroupClearBits(s_mqtt.stop_events, MQTT_IO_EVENT);
        }
        if (app_mem_level() == APP_MEM_CRITICAL) {
            const size_t largest = heap_caps_get_largest_free_block(MALLOC_CAP_DEFAULT);

            s_tele_shed_count++;
            if (s_tele_shed_count <= 3u || (s_tele_shed_count % 20u) == 0u) {
                ESP_LOGW(TAG, "telemetry shed #%u (heap critical: free=%u largest=%u)",
                         (unsigned)s_tele_shed_count,
                         (unsigned)esp_get_free_heap_size(), (unsigned)largest);
            }
            continue;
        }
        app_mqtt_publish_state();
        if ((bits & MQTT_IO_EVENT) != 0) {
            app_mqtt_publish_attributes();
        }
    }
}

/* mqtt.c 自己监听系统网络事件并在 STA 断连/拿到 IP 时启停客户端,
 * wifi.c 不再反向调用 mqtt,两条模块之间只保留 mqtt→wifi 的单向状态读取。 */
static void app_mqtt_network_event_handler(void *handler_args, esp_event_base_t event_base,
                                           int32_t event_id, void *event_data)
{
    (void)handler_args;
    (void)event_data;

    if (event_base == WIFI_EVENT && event_id == WIFI_EVENT_STA_DISCONNECTED) {
        ESP_LOGI(TAG, "STA disconnected, stopping MQTT client");
        app_copy_string(s_mqtt.last_error, sizeof(s_mqtt.last_error), "waiting_sta_ip");
        app_mqtt_stop();
    } else if (event_base == IP_EVENT && event_id == IP_EVENT_STA_GOT_IP) {
        if (!app_mqtt_schedule_restart()) {
            ESP_LOGE(TAG, "STA got IP: failed to schedule MQTT restart");
        }
    }
}

static void app_mqtt_register_network_events(void)
{
    static bool s_network_events_registered = false;
    esp_err_t err;

    if (s_network_events_registered) {
        return;
    }
    err = esp_event_handler_register(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED,
                                     app_mqtt_network_event_handler, NULL);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "register WIFI_EVENT_STA_DISCONNECTED handler failed: %s", esp_err_to_name(err));
        return;
    }
    err = esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP,
                                     app_mqtt_network_event_handler, NULL);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "register IP_EVENT_STA_GOT_IP handler failed: %s", esp_err_to_name(err));
        esp_event_handler_unregister(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED,
                                     app_mqtt_network_event_handler);
        return;
    }
    s_network_events_registered = true;
}

esp_err_t app_mqtt_start(void)
{
    app_mqtt_ensure_runtime_init();
    app_mqtt_register_network_events();

    app_mqtt_lock();
    s_mqtt.started = true;
    app_mqtt_unlock();

    /* telemetry 任务不再在此创建:apply_config 的停止流程会先退掉旧任务,
     * 成功路径统一由 app_mqtt_ensure_telemetry_task() 补建。 */
    return app_mqtt_apply_config();
}
