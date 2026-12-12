#define _GNU_SOURCE
#include <arpa/inet.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/select.h>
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
static int g_gate_entered;
static int g_notify_pending;
static int g_worker_done;
static int g_dns_called;
static dns_found_callback g_cb;
static void *g_cb_arg;
static int g_tcp_calls;
static uint32_t g_last_ip;
static pthread_t g_worker_tid;
static int g_worker_tid_valid;

typedef struct {
    TaskFunction_t fn;
    void *arg;
} start_arg_t;

static start_arg_t g_start_arg;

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
    pthread_t tid;
    struct timespec ts;

    (void)name;
    (void)stack;
    (void)prio;

    g_start_arg.fn = fn;
    g_start_arg.arg = arg;
    if (pthread_create(&tid, NULL, host_thread, &g_start_arg) != 0) {
        return 0;
    }
    g_worker_tid = tid;
    g_worker_tid_valid = 1;
    if (out != NULL) {
        *out = (TaskHandle_t)&g_start_arg;
    }

    clock_gettime(CLOCK_REALTIME, &ts);
    ts.tv_sec += 2;
    pthread_mutex_lock(&g_m);
    while (!g_gate_entered && !g_worker_done) {
        if (pthread_cond_timedwait(&g_c, &g_m, &ts) != 0) {
            break;
        }
    }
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
    /* No blocking/locking: keep the worker actively polling while the
     * callback thread writes s_dns.done. Advance slower than the real DNS
     * budget so the callback wins the race deterministically; TSan checks
     * whether the read/write pair is ordered by s_dns.mux. */
    (void)ticks;
    g_now_us += 1000;
    usleep(20);
}

err_t dns_gethostbyname(const char *name, ip_addr_t *addr,
                        dns_found_callback callback, void *arg)
{
    (void)name;
    (void)addr;
    pthread_mutex_lock(&g_m);
    g_cb = callback;
    g_cb_arg = arg;
    g_dns_called = 1;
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
    g_last_ip = sin->sin_addr.s_addr;
    g_tcp_calls++;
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

typedef struct {
    dns_found_callback cb;
    void *arg;
} callback_arg_t;

static void *callback_thread(void *p)
{
    callback_arg_t *a = (callback_arg_t *)p;
    ip_addr_t ip;

    ip.ip4.addr = htonl(0x01020304u);
    a->cb("poll-race", &ip, a->arg);
    return NULL;
}

static bool wait_dns_called(int timeout_ms)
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
    while (!g_dns_called && !g_worker_done) {
        if (pthread_cond_timedwait(&g_c, &g_m, &ts) != 0) {
            break;
        }
    }
    ok = g_dns_called != 0;
    pthread_mutex_unlock(&g_m);
    return ok;
}

static bool wait_done(int timeout_ms)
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

int main(void)
{
    callback_arg_t cb_arg;
    pthread_t cb_thread;

    snprintf(s_config.mqtt_host, sizeof(s_config.mqtt_host), "broker.test");
    s_config.mqtt_port = 1883;
    s_mqtt.client = (void *)(uintptr_t)0x1;
    s_mqtt.connected = true;
    s_mqtt.connected_gen = 1;

    if (app_netcheck_start(1) != ESP_OK) {
        printf("POLL_RACE start failed\n");
        return 1;
    }
    if (!wait_dns_called(2000)) {
        printf("POLL_RACE dns_called timeout\n");
        return 1;
    }

    pthread_mutex_lock(&g_m);
    cb_arg.cb = g_cb;
    cb_arg.arg = g_cb_arg;
    pthread_mutex_unlock(&g_m);
    if (cb_arg.cb == NULL) {
        printf("POLL_RACE missing callback\n");
        return 1;
    }

    /* Worker is spinning in nc_dns_done(); callback writes s_dns.done from
     * another thread without a test-side barrier. TSan checks the lock. */
    if (pthread_create(&cb_thread, NULL, callback_thread, &cb_arg) != 0) {
        printf("POLL_RACE callback thread failed\n");
        return 1;
    }
    pthread_join(cb_thread, NULL);

    if (!wait_done(2000)) {
        printf("POLL_RACE worker timeout\n");
        return 1;
    }
    if (g_tcp_calls != 1 || g_last_ip != htonl(0x01020304u)) {
        printf("POLL_RACE wrong result tcp=%d ip=%08x\n",
               g_tcp_calls, (unsigned)g_last_ip);
        return 1;
    }
    if (app_netcheck_state() != APP_NETCHECK_OK) {
        printf("POLL_RACE state=%d\n", (int)app_netcheck_state());
        return 1;
    }
    printf("DNS_POLL_RACE PASS\n");
    return 0;
}
