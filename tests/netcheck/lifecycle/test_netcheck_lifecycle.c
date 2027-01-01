#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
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
static int g_work_at_create_return;
static int g_work_at_notify;
static int g_done_before_publish;
static int g_gate_wait_timeout;
static bool g_port_timeout;
static int g_dns_calls;
static int g_tcp_calls;
static int g_base_dns;
static int g_base_tcp;
static uint32_t g_last_ip;
static uint16_t g_last_port;
static pthread_t g_worker_tid;
static int g_worker_tid_valid;

typedef struct {
    TaskFunction_t fn;
    void *arg;
} start_arg_t;

static start_arg_t g_start_args[8];

int64_t esp_timer_get_time(void) { return g_now_us; }
void vTaskDelay(TickType_t ticks) { g_now_us += (int64_t)ticks * 1000; }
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
    g_base_dns = g_dns_calls;
    g_base_tcp = g_tcp_calls;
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
    ts.tv_sec += 1;
    pthread_mutex_lock(&g_m);
    while (!g_gate_entered && !g_worker_done) {
        if (pthread_cond_timedwait(&g_c, &g_m, &ts) != 0) {
            break;
        }
    }
    g_done_before_publish = g_worker_done;
    g_gate_wait_timeout = (!g_gate_entered && !g_worker_done);
    g_work_at_create_return = (g_dns_calls != g_base_dns || g_tcp_calls != g_base_tcp);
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
    g_work_at_notify = (g_dns_calls != g_base_dns || g_tcp_calls != g_base_tcp);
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
    (void)callback;
    (void)arg;
    pthread_mutex_lock(&g_m);
    g_dns_calls++;
    pthread_mutex_unlock(&g_m);
    addr->ip4.addr = htonl(0x01020304u);
    return ERR_OK;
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
    pthread_mutex_unlock(&g_m);
    if (g_port_timeout) { errno = EINPROGRESS; return -1; }
    return 0;
}
int lwip_select(int nfds, fd_set *r, fd_set *w, fd_set *e, struct timeval *tv)
{
    (void)nfds; (void)r; (void)w; (void)e; (void)tv;
    if (g_port_timeout) { errno = EINPROGRESS; return 0; }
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
    g_work_at_create_return = 0;
    g_work_at_notify = 0;
    g_done_before_publish = 0;
    g_gate_wait_timeout = 0;
    g_dns_calls = 0;
    g_tcp_calls = 0;
    g_base_dns = 0;
    g_base_tcp = 0;
    g_last_ip = 0;
    g_last_port = 0;
    g_worker_tid_valid = 0;
    memset(&s_config, 0, sizeof(s_config));
    memset(&s_mqtt, 0, sizeof(s_mqtt));
    pthread_mutex_unlock(&g_m);
}

static bool test_task_gate(void)
{
    reset_all();
    snprintf(s_config.mqtt_host, sizeof(s_config.mqtt_host), "1.2.3.4");
    s_config.mqtt_port = 1883;
    s_mqtt.client = (void *)(uintptr_t)0x1;
    s_mqtt.connected = true;
    s_mqtt.connected_gen = 1;

    if (app_netcheck_start(1) != ESP_OK) return false;
    pthread_mutex_lock(&g_m);
    int create1 = g_create_count;
    int notify1 = g_notify_count;
    int gate1 = g_gate_entered;
    int work_create1 = g_work_at_create_return;
    int work_notify1 = g_work_at_notify;
    int done_before1 = g_done_before_publish;
    int timeout1 = g_gate_wait_timeout;
    pthread_mutex_unlock(&g_m);
    if (timeout1) {
        fprintf(stderr, "gate1 wait timeout create=%d notify=%d gate=%d done=%d\n",
                create1, notify1, gate1, done_before1);
        host_abandon_worker();
        return false;
    }
    if (create1 != 1 || notify1 != 1 || gate1 != 1) {
        fprintf(stderr, "gate1 create=%d notify=%d gate=%d done_before=%d work_create=%d\n",
                create1, notify1, gate1, done_before1, work_create1);
        host_abandon_worker();
        return false;
    }
    if (work_create1 || work_notify1) {
        fprintf(stderr, "gate1 work_create=%d work_notify=%d\n", work_create1, work_notify1);
        host_abandon_worker();
        return false;
    }

    if (!host_wait_done(2000) || app_netcheck_state() != APP_NETCHECK_OK) {
        host_abandon_worker();
        return false;
    }

    s_mqtt.connected_gen = 2;
    if (app_netcheck_start(2) != ESP_OK) return false;
    pthread_mutex_lock(&g_m);
    int create2 = g_create_count;
    int notify2 = g_notify_count;
    int gate2 = g_gate_entered;
    int work_create2 = g_work_at_create_return;
    int work_notify2 = g_work_at_notify;
    int done_before2 = g_done_before_publish;
    int timeout2 = g_gate_wait_timeout;
    pthread_mutex_unlock(&g_m);
    if (timeout2) {
        fprintf(stderr, "gate2 wait timeout create=%d notify=%d gate=%d done=%d\n",
                create2, notify2, gate2, done_before2);
        host_abandon_worker();
        return false;
    }
    if (create2 != 2 || notify2 != 2 || gate2 != 1 || done_before2 != 0) {
        fprintf(stderr, "gate2 create=%d notify=%d gate=%d done_before=%d\n",
                create2, notify2, gate2, done_before2);
        host_abandon_worker();
        return false;
    }
    if (work_create2 || work_notify2) {
        fprintf(stderr, "gate2 work_create=%d work_notify=%d\n", work_create2, work_notify2);
        host_abandon_worker();
        return false;
    }

    if (!host_wait_done(2000)) {
        host_abandon_worker();
        return false;
    }
    return app_netcheck_state() == APP_NETCHECK_OK;
}

static bool test_probe(void)
{
    reset_all();
    strcpy(s_config.mqtt_host, "test.invalid");
    s_config.mqtt_port = 1883;
    s_mqtt.client = (void *)(uintptr_t)1;
    app_netcheck_result_t a,b,c;
    g_port_timeout = true;
    if (app_netcheck_start(11) != ESP_OK || !host_wait_done(2000) ||
        !app_netcheck_read_done(11,&a) || a.probe.tcp != NC_TIMEOUT ||
        a.probe.tcp_errno != ETIMEDOUT || a.probe.attempts != 3 ||
        a.probe.timeouts != 3 || a.probe.dns != NC_OK || a.probe.mqtt != NC_UNCHECKED) return false;
    g_port_timeout = false;
    s_mqtt.fatal_error = true;
    if (app_netcheck_start(12) != ESP_OK || !host_wait_done(2000) ||
        !app_netcheck_read_done(12,&b) || b.probe.tcp != NC_OK || b.probe.tcp_errno ||
        b.probe.mqtt != NC_REJECTED || b.outcome != APP_NETCHECK_OUT_FAIL_MQTT) return false;
    s_mqtt.fatal_error = false;
    s_mqtt.connected_gen = 13;
    s_mqtt.connected = true;
    return app_netcheck_start(13) == ESP_OK && host_wait_done(2000) &&
           app_netcheck_read_done(13,&c) && c.outcome == APP_NETCHECK_OUT_OK &&
           c.probe.mqtt == NC_OK && c.probe.attempts == 1 && !c.probe.timeouts &&
           !app_netcheck_read_done(11,NULL);
}

typedef bool (*test_fn_t)(void);
typedef struct { const char *name; test_fn_t fn; } case_t;

int main(void)
{
    static const case_t cases[] = {
        {"TASK_GATE", test_task_gate},
        {"WIFI02_TCP_TIMEOUT_REJECT_RECOVER", test_probe},
    };
    int failed = 0;

    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        pid_t pid = fork();
        if (pid == 0) {
            _exit(cases[i].fn() ? 0 : 1);
        }
        if (pid < 0) {
            printf("%s FORK_FAIL\n", cases[i].name);
            failed++;
            continue;
        }
        int status = 0;
        if (waitpid(pid, &status, 0) < 0) {
            printf("%s WAIT_FAIL\n", cases[i].name);
            failed++;
            continue;
        }
        if (WIFEXITED(status) && WEXITSTATUS(status) == 0) {
            printf("%s PASS\n", cases[i].name);
        } else {
            printf("%s FAIL\n", cases[i].name);
            failed++;
        }
    }
    printf("summary: %d failed\n", failed);
    return failed == 0 ? 0 : 1;
}
