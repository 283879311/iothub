#define _GNU_SOURCE
#include <arpa/inet.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/dns.h"
#include "lwip/sockets.h"
#include "config.h"
#include "mqtt.h"
#include "netcheck.h"

void host_log_sink(const char *tag, const char *fmt, ...)
{
    (void)tag;
    (void)fmt;
}

app_config_t s_config;
app_mqtt_state_t s_mqtt;

static pthread_mutex_t g_m = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_c = PTHREAD_COND_INITIALIZER;
static int64_t g_now_us = 1000000;
static int g_create_count;
static int g_notify_count;
static int g_notify_pending;
static int g_gate_entered;
static int g_worker_done;
static int g_gate_wait_timeout;
static pthread_t g_worker_tid;
static int g_worker_tid_valid;

static int g_dns_calls;
static dns_found_callback g_dns_cb[4];
static void *g_dns_arg[4];
static int g_tcp_calls;
static uint32_t g_last_ip;
static uint16_t g_last_port;

/* Worker-side DNS polls block here until the test injects callbacks. */
static int g_poll_count;
static int g_poll_waiting;

typedef struct {
    TaskFunction_t fn;
    void *arg;
} start_arg_t;

static start_arg_t g_start_args[4];

int64_t esp_timer_get_time(void) { return g_now_us; }
uint32_t uxTaskGetStackHighWaterMark(TaskHandle_t task) { (void)task; return 0; }

static void *host_thread(void *p)
{
    start_arg_t *a = (start_arg_t *)p;
    a->fn(a->arg);
    return NULL;
}

BaseType_t xTaskCreate(TaskFunction_t fn, const char *name, uint32_t stack,
                       void *arg, UBaseType_t prio, TaskHandle_t *out)
{
    struct timespec ts;
    pthread_t tid;
    int idx;

    (void)name;
    (void)stack;
    (void)prio;

    pthread_mutex_lock(&g_m);
    idx = ++g_create_count;
    g_gate_entered = 0;
    g_worker_done = 0;
    g_notify_pending = 0;
    g_gate_wait_timeout = 0;
    g_start_args[idx].fn = fn;
    g_start_args[idx].arg = arg;
    pthread_mutex_unlock(&g_m);

    if (pthread_create(&tid, NULL, host_thread, &g_start_args[idx]) != 0) {
        return 0;
    }
    pthread_mutex_lock(&g_m);
    g_worker_tid = tid;
    g_worker_tid_valid = 1;
    pthread_mutex_unlock(&g_m);
    if (out != NULL) {
        *out = (TaskHandle_t)&g_start_args[idx];
    }

    clock_gettime(CLOCK_REALTIME, &ts);
    ts.tv_sec += 2;
    pthread_mutex_lock(&g_m);
    while (!g_gate_entered && !g_worker_done) {
        if (pthread_cond_timedwait(&g_c, &g_m, &ts) != 0) {
            break;
        }
    }
    g_gate_wait_timeout = (!g_gate_entered && !g_worker_done);
    pthread_mutex_unlock(&g_m);
    return pdPASS;
}

uint32_t ulTaskNotifyTake(BaseType_t clear, TickType_t wait)
{
    (void)wait;
    pthread_mutex_lock(&g_m);
    g_gate_entered = 1;
    pthread_cond_broadcast(&g_c);
    while (!g_notify_pending) {
        pthread_cond_wait(&g_c, &g_m);
    }
    if (clear) {
        g_notify_pending = 0;
    }
    pthread_mutex_unlock(&g_m);
    return 1;
}

void xTaskNotifyGive(TaskHandle_t task)
{
    (void)task;
    pthread_mutex_lock(&g_m);
    g_notify_count++;
    g_notify_pending = 1;
    pthread_cond_broadcast(&g_c);
    pthread_mutex_unlock(&g_m);
}

void vTaskDelete(TaskHandle_t task)
{
    (void)task;
    pthread_mutex_lock(&g_m);
    g_worker_done = 1;
    pthread_cond_broadcast(&g_c);
    pthread_mutex_unlock(&g_m);
}

void vTaskDelay(TickType_t ticks)
{
    pthread_mutex_lock(&g_m);
    g_now_us += (int64_t)ticks * 1000;
    if (g_dns_calls > 0 && g_tcp_calls == 0) {
        g_poll_count++;
        g_poll_waiting = 1;
        pthread_cond_broadcast(&g_c);
        while (g_poll_waiting) {
            pthread_cond_wait(&g_c, &g_m);
        }
    }
    pthread_mutex_unlock(&g_m);
}

static void host_release_poll(void)
{
    pthread_mutex_lock(&g_m);
    g_poll_waiting = 0;
    pthread_cond_broadcast(&g_c);
    pthread_mutex_unlock(&g_m);
}

static bool host_wait_poll_at_least(int want, int timeout_ms)
{
    struct timespec ts;
    bool ok;

    clock_gettime(CLOCK_REALTIME, &ts);
    ts.tv_sec += timeout_ms / 1000;
    ts.tv_nsec += (long)(timeout_ms % 1000) * 1000000L;
    if (ts.tv_nsec >= 1000000000L) {
        ts.tv_sec++;
        ts.tv_nsec -= 1000000000L;
    }
    pthread_mutex_lock(&g_m);
    while (g_poll_count < want && g_tcp_calls == 0) {
        if (pthread_cond_timedwait(&g_c, &g_m, &ts) != 0) {
            break;
        }
    }
    ok = (g_tcp_calls == 0 && g_poll_count >= want);
    pthread_mutex_unlock(&g_m);
    return ok;
}

/* 0 = new DNS poll entered; 1 = TCP already used the stale callback; -1 = timeout */
static int host_wait_poll_or_tcp(int want_poll, int timeout_ms)
{
    struct timespec ts;
    int result;

    clock_gettime(CLOCK_REALTIME, &ts);
    ts.tv_sec += timeout_ms / 1000;
    ts.tv_nsec += (long)(timeout_ms % 1000) * 1000000L;
    if (ts.tv_nsec >= 1000000000L) {
        ts.tv_sec++;
        ts.tv_nsec -= 1000000000L;
    }
    pthread_mutex_lock(&g_m);
    while (g_poll_count < want_poll && g_tcp_calls == 0) {
        if (pthread_cond_timedwait(&g_c, &g_m, &ts) != 0) {
            break;
        }
    }
    if (g_tcp_calls != 0) {
        result = 1;
    } else if (g_poll_count >= want_poll) {
        result = 0;
    } else {
        result = -1;
    }
    pthread_mutex_unlock(&g_m);
    return result;
}

static bool host_wait_done(int timeout_ms)
{
    struct timespec ts;
    bool done;
    pthread_t tid;
    int valid;

    clock_gettime(CLOCK_REALTIME, &ts);
    ts.tv_sec += timeout_ms / 1000;
    ts.tv_nsec += (long)(timeout_ms % 1000) * 1000000L;
    if (ts.tv_nsec >= 1000000000L) {
        ts.tv_sec++;
        ts.tv_nsec -= 1000000000L;
    }
    pthread_mutex_lock(&g_m);
    while (!g_worker_done) {
        if (pthread_cond_timedwait(&g_c, &g_m, &ts) != 0) {
            break;
        }
    }
    done = g_worker_done != 0;
    tid = g_worker_tid;
    valid = g_worker_tid_valid;
    /* 线程收尾权只转移一次：无论 join 还是 detach,取走句柄时即清 valid。 */
    g_worker_tid_valid = 0;
    pthread_mutex_unlock(&g_m);
    if (valid) {
        if (done) {
            pthread_join(tid, NULL);
        } else {
            pthread_detach(tid);
        }
    }
    return done;
}

static void host_abandon_worker(void)
{
    pthread_t tid;
    int valid;

    pthread_mutex_lock(&g_m);
    tid = g_worker_tid;
    valid = g_worker_tid_valid;
    g_worker_tid_valid = 0;
    pthread_mutex_unlock(&g_m);
    if (valid) {
        pthread_detach(tid);
    }
}

err_t dns_gethostbyname(const char *name, ip_addr_t *addr,
                        dns_found_callback callback, void *arg)
{
    (void)name;
    (void)addr;
    pthread_mutex_lock(&g_m);
    int idx = g_dns_calls++;
    if (idx < (int)(sizeof(g_dns_cb) / sizeof(g_dns_cb[0]))) {
        g_dns_cb[idx] = callback;
        g_dns_arg[idx] = arg;
    }
    pthread_cond_broadcast(&g_c);
    pthread_mutex_unlock(&g_m);
    return ERR_INPROGRESS;
}

int lwip_socket(int domain, int type, int protocol)
{
    (void)domain; (void)type; (void)protocol;
    return 3;
}
int lwip_fcntl(int fd, int cmd, int val) { (void)fd; (void)cmd; (void)val; return 0; }
int lwip_connect(int fd, const struct sockaddr *addr, socklen_t len)
{
    (void)fd; (void)len;
    const struct sockaddr_in *sin = (const struct sockaddr_in *)(const void *)addr;
    pthread_mutex_lock(&g_m);
    g_last_ip = sin->sin_addr.s_addr;
    g_last_port = ntohs(sin->sin_port);
    g_tcp_calls++;
    pthread_cond_broadcast(&g_c);
    pthread_mutex_unlock(&g_m);
    return 0;
}
int lwip_select(int nfds, fd_set *r, fd_set *w, fd_set *e, struct timeval *tv)
{
    (void)nfds; (void)r; (void)w; (void)e; (void)tv;
    return 1;
}
int lwip_getsockopt(int fd, int level, int opt, void *val, socklen_t *len)
{
    (void)fd; (void)level; (void)opt; (void)len;
    if (val != NULL) {
        *(int *)val = 0;
    }
    return 0;
}
int lwip_close(int fd) { (void)fd; return 0; }
uint16_t lwip_htons(uint16_t v) { return htons(v); }

void app_config_lock(void) { }
void app_config_unlock(void) { }
void app_mqtt_lock(void) { }
void app_mqtt_unlock(void) { }
void app_mqtt_poke_restart(void) { }

static void reset_all(void)
{
    pthread_mutex_lock(&g_m);
    g_now_us = 1000000;
    g_create_count = 0;
    g_notify_count = 0;
    g_notify_pending = 0;
    g_gate_entered = 0;
    g_worker_done = 0;
    g_gate_wait_timeout = 0;
    g_dns_calls = 0;
    memset(g_dns_cb, 0, sizeof(g_dns_cb));
    memset(g_dns_arg, 0, sizeof(g_dns_arg));
    g_tcp_calls = 0;
    g_last_ip = 0;
    g_last_port = 0;
    g_poll_count = 0;
    g_poll_waiting = 0;
    g_worker_tid_valid = 0;
    memset(&s_config, 0, sizeof(s_config));
    memset(&s_mqtt, 0, sizeof(s_mqtt));
    pthread_mutex_unlock(&g_m);
}

static bool test_dns_gen_race(void)
{
    ip_addr_t old_ip;
    ip_addr_t new_ip;
    dns_found_callback old_cb;
    dns_found_callback new_cb;
    void *old_arg;
    void *new_arg;
    int poll_result;

    reset_all();
    snprintf(s_config.mqtt_host, sizeof(s_config.mqtt_host), "broker.test");
    s_config.mqtt_port = 1883;
    s_mqtt.client = (void *)(uintptr_t)0x1;
    s_mqtt.connected = true;
    s_mqtt.connected_gen = 1;

    if (app_netcheck_start(1) != ESP_OK) {
        fprintf(stderr, "start gen1 failed\n");
        return false;
    }
    if (g_gate_wait_timeout) {
        fprintf(stderr, "worker gate timeout\n");
        host_abandon_worker();
        return false;
    }
    if (!host_wait_poll_at_least(1, 2000)) {
        fprintf(stderr, "gen1 dns poll not reached (dns=%d tcp=%d)\n",
                g_dns_calls, g_tcp_calls);
        host_abandon_worker();
        return false;
    }

    /* gen1 is blocked in its DNS wait. Queue gen2, then let gen1 observe
     * supersession and hand the single worker to gen2. */
    s_mqtt.connected_gen = 2;
    if (app_netcheck_start(2) != ESP_OK) {
        fprintf(stderr, "start gen2 failed\n");
        host_abandon_worker();
        return false;
    }
    host_release_poll();
    if (!host_wait_poll_at_least(2, 2000)) {
        fprintf(stderr, "gen2 dns poll not reached (dns=%d tcp=%d)\n",
                g_dns_calls, g_tcp_calls);
        host_abandon_worker();
        return false;
    }

    pthread_mutex_lock(&g_m);
    old_cb = g_dns_cb[0];
    old_arg = g_dns_arg[0];
    new_cb = g_dns_cb[1];
    new_arg = g_dns_arg[1];
    pthread_mutex_unlock(&g_m);
    if (old_cb == NULL || new_cb == NULL) {
        fprintf(stderr, "missing dns callbacks\n");
        host_abandon_worker();
        return false;
    }

    /* Late gen1 callback arrives while gen2 is still waiting. Old code stores
     * this IP into the shared slot; fixed code must discard it by token. */
    old_ip.ip4.addr = htonl(0x0A000001u);
    old_cb("old-generation", &old_ip, old_arg);
    host_release_poll();

    poll_result = host_wait_poll_or_tcp(3, 2000);
    if (poll_result == 1) {
        host_wait_done(2000);
        fprintf(stderr, "DNS_RACE_REPRODUCED old_ip=%08x tcp=%d\n",
                (unsigned)g_last_ip, g_tcp_calls);
        return false;
    }
    if (poll_result != 0) {
        fprintf(stderr, "gen2 did not continue after stale callback (poll=%d tcp=%d)\n",
                g_poll_count, g_tcp_calls);
        host_abandon_worker();
        return false;
    }

    new_ip.ip4.addr = htonl(0x01020304u);
    new_cb("new-generation", &new_ip, new_arg);
    host_release_poll();

    if (!host_wait_done(2000)) {
        fprintf(stderr, "worker did not finish\n");
        host_abandon_worker();
        return false;
    }
    if (g_dns_calls != 2 || g_tcp_calls != 1) {
        fprintf(stderr, "unexpected calls dns=%d tcp=%d\n", g_dns_calls, g_tcp_calls);
        return false;
    }
    if (g_last_ip != htonl(0x01020304u)) {
        fprintf(stderr, "wrong tcp target %08x (stale=%08x)\n",
                (unsigned)g_last_ip, (unsigned)htonl(0x0A000001u));
        return false;
    }
    if (app_netcheck_state() != APP_NETCHECK_OK) {
        fprintf(stderr, "unexpected netcheck state %d\n", (int)app_netcheck_state());
        return false;
    }
    return true;
}

int main(void)
{
    bool ok = test_dns_gen_race();
    printf("DNS_GEN_RACE %s\n", ok ? "PASS" : "FAIL");
    return ok ? 0 : 1;
}
