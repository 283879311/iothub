#define _GNU_SOURCE
#include <errno.h>
#include <pthread.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "cmd_context.h"
#include "cmd_net_job.h"
#include "job_port_shim.h"
#include "operation.h"
#include "operation_state.h"
#include "rtos_shim.h"

/* ------------------------------------------------------------------ */
/* run context / operation helpers                                     */
/* ------------------------------------------------------------------ */
typedef struct {
    pthread_mutex_t m;
    pthread_cond_t c;
    bool entered;
    bool release;
    uint32_t gen;
} run_ctx_t;

/* 生产 API 把 &s_job 作为 run_fn 的 ctx 传入，不再透传测试上下文。
 * 测试侧按 operation 指针登记自己的 run_ctx_t；worker 可能先于登记进入
 * run_fn，因此查找带超时等待，避免把 &s_job 强转成 run_ctx_t*。
 *
 * 生命周期：每个用例中的 run_ctx_t 均使用 static 存储（见各用例），
 * 覆盖整个 fork 子进程；operation worker 最迟在进程退出时终止，因此
 * 注册表返回的裸指针在 worker 使用期间始终有效，不依赖调用栈帧存活。 */
#define RUN_CTX_MAX 8
typedef struct {
    app_operation_t *op;
    run_ctx_t *ctx;
} run_ctx_entry_t;

typedef enum {
    RUN_CTX_REG_OK = 0,
    RUN_CTX_REG_IDEMPOTENT,   /* 同 op、同 ctx 重复登记 */
    RUN_CTX_REG_CONFLICT,     /* 同 op、不同 ctx */
    RUN_CTX_REG_FULL,         /* 容量不足 */
    RUN_CTX_REG_INIT_FAILED,  /* 条件变量/属性初始化失败 */
} run_ctx_reg_result_t;

static pthread_mutex_t g_ctx_m = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_ctx_c;
static pthread_once_t g_ctx_once = PTHREAD_ONCE_INIT;
static run_ctx_entry_t g_ctxs[RUN_CTX_MAX];
static int g_ctx_count;
static bool g_ctx_ready;
static int g_ctx_init_err;
/* 仅 host 测试可见：验证失败路径确实执行了 attr 初始化/销毁。 */
static int g_ctx_attr_inits;
static int g_ctx_attr_destroys;

/* fail_at: 0=正常；1=模拟 setclock 失败；2=模拟 cond_init 失败。
 * 这是测试侧失败路径注入，不是真实 pthread API 故障注入；失败时统一
 * 销毁已成功初始化的 attr，并保留根因错误码。 */
static bool run_ctx_cond_init_impl(int fail_at, int *err_out)
{
    pthread_condattr_t attr;
    int rc;
    int destroy_rc;

    rc = pthread_condattr_init(&attr);
    if (rc != 0) {
        *err_out = rc;
        return false;
    }
    g_ctx_attr_inits++;
    if (fail_at == 1) {
        rc = EINVAL;
        goto fail;
    }
    rc = pthread_condattr_setclock(&attr, CLOCK_MONOTONIC);
    if (rc != 0) {
        goto fail;
    }
    if (fail_at == 2) {
        rc = EINVAL;
        goto fail;
    }
    rc = pthread_cond_init(&g_ctx_c, &attr);
    if (rc != 0) {
        goto fail;
    }
    destroy_rc = pthread_condattr_destroy(&attr);
    if (destroy_rc != 0) {
        fprintf(stderr, "run_ctx: condattr_destroy failed rc=%d\n", destroy_rc);
    } else {
        g_ctx_attr_destroys++;
    }
    return true;

fail:
    *err_out = rc;
    destroy_rc = pthread_condattr_destroy(&attr);
    if (destroy_rc != 0) {
        fprintf(stderr, "run_ctx: condattr_destroy failed rc=%d (root err=%d)\n",
                destroy_rc, rc);
    } else {
        g_ctx_attr_destroys++;
    }
    return false;
}

static void run_ctx_cond_init(void)
{
    int rc = 0;

    if (!run_ctx_cond_init_impl(0, &rc)) {
        g_ctx_init_err = rc;
        fprintf(stderr, "run_ctx: monotonic cond init failed rc=%d\n", rc);
        return;
    }
    g_ctx_ready = true;
}

static bool run_ctx_registry_init(void)
{
    int rc = pthread_once(&g_ctx_once, run_ctx_cond_init);

    if (rc != 0) {
        fprintf(stderr, "run_ctx: pthread_once failed rc=%d\n", rc);
        return false;
    }
    return g_ctx_ready;
}

static run_ctx_reg_result_t run_ctx_register(app_operation_t *op, run_ctx_t *r)
{
    run_ctx_reg_result_t result = RUN_CTX_REG_FULL;

    if (!run_ctx_registry_init()) {
        return RUN_CTX_REG_INIT_FAILED;
    }
    pthread_mutex_lock(&g_ctx_m);
    for (int i = 0; i < g_ctx_count; i++) {
        if (g_ctxs[i].op == op) {
            result = (g_ctxs[i].ctx == r) ? RUN_CTX_REG_IDEMPOTENT
                                          : RUN_CTX_REG_CONFLICT;
            pthread_mutex_unlock(&g_ctx_m);
            return result;
        }
    }
    if (g_ctx_count < RUN_CTX_MAX) {
        g_ctxs[g_ctx_count].op = op;
        g_ctxs[g_ctx_count].ctx = r;
        g_ctx_count++;
        result = RUN_CTX_REG_OK;
    }
    pthread_cond_broadcast(&g_ctx_c);
    pthread_mutex_unlock(&g_ctx_m);
    return result;
}

static bool run_ctx_register_or_fail(app_operation_t *op, run_ctx_t *r,
                                     const char *where)
{
    run_ctx_reg_result_t result = run_ctx_register(op, r);

    if (result == RUN_CTX_REG_OK || result == RUN_CTX_REG_IDEMPOTENT) {
        return true;
    }
    fprintf(stderr, "%s: run_ctx_register failed result=%d op=%s\n",
            where, (int)result, app_operation_id(op));
    return false;
}

static void run_ctx_unregister(app_operation_t *op, run_ctx_t *r)
{
    if (!run_ctx_registry_init()) {
        return;
    }
    pthread_mutex_lock(&g_ctx_m);
    for (int i = 0; i < g_ctx_count; i++) {
        if (g_ctxs[i].op == op && g_ctxs[i].ctx == r) {
            g_ctxs[i] = g_ctxs[--g_ctx_count];
            break;
        }
    }
    pthread_mutex_unlock(&g_ctx_m);
}

static run_ctx_t *run_ctx_find(app_operation_t *op, int timeout_ms)
{
    struct timespec ts;
    run_ctx_t *found = NULL;

    if (!run_ctx_registry_init()) {
        return NULL;
    }
    clock_gettime(CLOCK_MONOTONIC, &ts);
    ts.tv_sec += timeout_ms / 1000;
    ts.tv_nsec += (long)(timeout_ms % 1000) * 1000000L;
    if (ts.tv_nsec >= 1000000000L) {
        ts.tv_sec++;
        ts.tv_nsec -= 1000000000L;
    }
    pthread_mutex_lock(&g_ctx_m);
    for (;;) {
        for (int i = 0; i < g_ctx_count; i++) {
            if (g_ctxs[i].op == op) {
                found = g_ctxs[i].ctx;
                break;
            }
        }
        if (found != NULL ||
            pthread_cond_timedwait(&g_ctx_c, &g_ctx_m, &ts) != 0) {
            break;
        }
    }
    pthread_mutex_unlock(&g_ctx_m);
    return found;
}

static esp_err_t test_run(app_operation_t *op, void *v)
{
    run_ctx_t *r;
    app_operation_status_t st;

    (void)v;
    r = run_ctx_find(op, 2000);
    if (r == NULL) {
        return ESP_ERR_INVALID_ARG;
    }
    if (!app_operation_get_status(op, &st)) {
        run_ctx_unregister(op, r);
        return ESP_ERR_INVALID_ARG;
    }
    pthread_mutex_lock(&r->m);
    r->gen = st.generation;
    r->entered = true;
    pthread_cond_broadcast(&r->c);
    while (!r->release) {
        pthread_cond_wait(&r->c, &r->m);
    }
    pthread_mutex_unlock(&r->m);
    run_ctx_unregister(op, r);
    return ESP_OK;
}

static bool run_ctx_init(run_ctx_t *r)
{
    int rc;

    memset(r, 0, sizeof(*r));
    rc = pthread_mutex_init(&r->m, NULL);
    if (rc != 0) {
        fprintf(stderr, "run_ctx: mutex_init failed rc=%d\n", rc);
        return false;
    }
    rc = pthread_cond_init(&r->c, NULL);
    if (rc != 0) {
        int destroy_rc;

        fprintf(stderr, "run_ctx: worker cond_init failed rc=%d\n", rc);
        destroy_rc = pthread_mutex_destroy(&r->m);
        if (destroy_rc != 0) {
            fprintf(stderr, "run_ctx: mutex_destroy failed rc=%d\n", destroy_rc);
        }
        return false;
    }
    return true;
}

static bool start_op(run_ctx_t *r, app_operation_t **out, uint32_t ttl_ms,
                     const char *ssid)
{    app_cmd_context_t ctx = app_cmd_ctx_entry(APP_CMD_SOURCE_BLE);
    app_operation_t *op = NULL;
    bool ok = false;

    if (!run_ctx_init(r)) {
        return false;
    }
    app_cmd_net_job_lock();
    if (app_cmd_net_job_begin_locked(APP_CMD_SOURCE_BLE, APP_OPERATION_OWNER_BLE,
                                     &ctx, ssid, "pass", NULL, ttl_ms, 300000,
                                     test_run, &op) == APP_CMD_NET_JOB_BEGIN_OK) {
        ok = true;
    }
    app_cmd_net_job_unlock();
    if (!ok) {
        return false;
    }
    if (!run_ctx_register_or_fail(op, r, "start_op")) {
        *out = op;
        return false;
    }
    pthread_mutex_lock(&r->m);
    for (int i = 0; i < 400 && !r->entered; i++) {
        struct timespec ts;
        clock_gettime(CLOCK_REALTIME, &ts);
        ts.tv_nsec += 5 * 1000 * 1000;
        if (ts.tv_nsec >= 1000000000L) {
            ts.tv_sec++;
            ts.tv_nsec -= 1000000000L;
        }
        pthread_cond_timedwait(&r->c, &r->m, &ts);
    }
    ok = r->entered;
    pthread_mutex_unlock(&r->m);
    *out = op;
    return ok;
}

/* 只建立 job/operation,不等待 worker 运行。用于 A 的 run_fn 占住唯一
 * operation worker 时创建 B/E;此时 B/E 为 ACCEPTED,job 归属仍可验证。 */
static bool begin_job_only(run_ctx_t *r, app_operation_t **out, uint32_t ttl_ms,
                           const char *ssid)
{
    app_cmd_context_t ctx = app_cmd_ctx_entry(APP_CMD_SOURCE_BLE);
    app_operation_t *op = NULL;
    bool ok = false;

    if (!run_ctx_init(r)) {
        return false;
    }
    app_cmd_net_job_lock();
    if (app_cmd_net_job_begin_locked(APP_CMD_SOURCE_BLE, APP_OPERATION_OWNER_BLE,
                                     &ctx, ssid, "pass", NULL, ttl_ms, 300000,
                                     test_run, &op) == APP_CMD_NET_JOB_BEGIN_OK) {
        ok = true;
    }
    app_cmd_net_job_unlock();
    if (ok && !run_ctx_register_or_fail(op, r, "begin_job_only")) {
        ok = false;
    }
    *out = op;
    return ok;
}

static bool wait_op_state(app_operation_t *op, app_op_state_t want, int timeout_ms)
{
    for (int i = 0; i < timeout_ms / 5; i++) {
        app_operation_status_t st;
        if (app_operation_get_status(op, &st) && st.state == want) {
            return true;
        }
        usleep(5000);
    }
    return false;
}

static app_cmd_net_job_snap_t job_snapshot(void)
{
    app_cmd_net_job_snap_t s;
    app_cmd_net_job_lock();
    app_cmd_net_job_snapshot_locked(&s);
    app_cmd_net_job_unlock();
    return s;
}

static app_cmd_net_trial_snap_t trial_snapshot(void)
{
    app_cmd_net_trial_snap_t s;
    app_cmd_net_job_lock();
    app_cmd_net_trial_snapshot_locked(&s);
    app_cmd_net_job_unlock();
    return s;
}

static app_operation_cleanup_state_t claim_state(app_operation_t *op, uint32_t gen)
{
    return app_operation_cleanup_result(op, gen);
}

/* ------------------------------------------------------------------ */
/* hook controller                                                     */
/* ------------------------------------------------------------------ */
static pthread_mutex_t g_hook_m = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_hook_c = PTHREAD_COND_INITIALIZER;
static const char *g_wait_point;
static bool g_hook_reached;
static bool g_hook_release;
static int g_before_state = -1;

static void hook_fn(const char *point, app_operation_t *op, uint32_t gen)
{
    (void)gen;
    if (strcmp(point, "cleanup_before_complete") == 0 && op != NULL) {
        app_operation_status_t st;
        if (app_operation_get_status(op, &st)) {
            g_before_state = (int)st.state;
        }
    }
    pthread_mutex_lock(&g_hook_m);
    /* 只有目标 point 才报告 reached 并阻塞；其它 hook 直接放行，避免
     * 后续新增用例时把非目标 hook 误判为已到达。 */
    if (g_wait_point != NULL && strcmp(point, g_wait_point) == 0) {
        g_hook_reached = true;
        pthread_cond_broadcast(&g_hook_c);
        while (!g_hook_release) {
            pthread_cond_wait(&g_hook_c, &g_hook_m);
        }
    }
    pthread_mutex_unlock(&g_hook_m);
}

static void hook_wait_for(const char *point)
{
    pthread_mutex_lock(&g_hook_m);
    g_wait_point = point;
    g_hook_reached = false;
    g_hook_release = false;
    pthread_mutex_unlock(&g_hook_m);
}

static bool hook_wait_reached(int timeout_ms)
{
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    ts.tv_sec += timeout_ms / 1000;
    ts.tv_nsec += (long)(timeout_ms % 1000) * 1000000L;
    if (ts.tv_nsec >= 1000000000L) {
        ts.tv_sec++;
        ts.tv_nsec -= 1000000000L;
    }
    pthread_mutex_lock(&g_hook_m);
    while (!g_hook_reached) {
        if (pthread_cond_timedwait(&g_hook_c, &g_hook_m, &ts) != 0) {
            break;
        }
    }
    bool ok = g_hook_reached;
    pthread_mutex_unlock(&g_hook_m);
    return ok;
}

static void hook_release(void)
{
    pthread_mutex_lock(&g_hook_m);
    g_hook_release = true;
    pthread_cond_broadcast(&g_hook_c);
    pthread_mutex_unlock(&g_hook_m);
}

/* ------------------------------------------------------------------ */
/* worker threads                                                      */
/* ------------------------------------------------------------------ */
typedef struct {
    app_operation_t *op;
    uint32_t gen;
    app_cmd_net_trial_store_result_t store_result;
    bool owned_result;
} job_arg_t;

static void *trial_store_thread(void *p)
{
    job_arg_t *a = (job_arg_t *)p;
    a->store_result = app_cmd_net_trial_store("A", "pass", APP_CMD_SOURCE_BLE,
                                              "op-A", NULL, a->op, NULL);
    return NULL;
}

static void *netcheck_thread(void *p)
{
    job_arg_t *a = (job_arg_t *)p;
    a->owned_result = app_cmd_net_job_set_netcheck_gen(a->op, a->gen, 0xABC);
    return NULL;
}

static void *stages_thread(void *p)
{
    job_arg_t *a = (job_arg_t *)p;
    a->owned_result = app_cmd_net_job_set_stages(a->op, a->gen, true, true, true, true);
    return NULL;
}

static void *clear_thread(void *p)
{
    job_arg_t *a = (job_arg_t *)p;
    a->owned_result = app_cmd_net_job_clear_if_owned(a->op, a->gen);
    return NULL;
}

typedef struct {
    app_operation_t *op;
    bool result;
} cleanup_arg_t;

static void *cleanup_thread(void *p)
{
    cleanup_arg_t *a = (cleanup_arg_t *)p;
    a->result = app_cmd_net_cleanup_run(a->op, NULL);
    return NULL;
}

/* ------------------------------------------------------------------ */
/* init / ticker                                                       */
/* ------------------------------------------------------------------ */
static void *ticker(void *arg)
{
    (void)arg;
    for (;;) {
        op_test_advance_us(1000);
        usleep(1000);
    }
    return NULL;
}

static bool thread_start(pthread_t *th, void *(*fn)(void *), void *arg,
                         const char *where)
{
    int rc = pthread_create(th, NULL, fn, arg);

    if (rc != 0) {
        fprintf(stderr, "%s: pthread_create failed rc=%d\n", where, rc);
        return false;
    }
    return true;
}

static void init_all(void)
{
    pthread_t t;
    int rc;

    job_test_port_reset();
    job_test_port_install();
    if (app_operation_init() != ESP_OK) {
        fprintf(stderr, "operation init failed\n");
        _exit(2);
    }
    app_cmd_net_job_test_hook_set(hook_fn);
    rc = pthread_create(&t, NULL, ticker, NULL);
    if (rc != 0) {
        fprintf(stderr, "ticker: pthread_create failed rc=%d\n", rc);
        _exit(2);
    }
    rc = pthread_detach(t);
    if (rc != 0) {
        fprintf(stderr, "ticker: pthread_detach failed rc=%d\n", rc);
        _exit(2);
    }
}

/* ------------------------------------------------------------------ */
/* cases                                                               */
/* ------------------------------------------------------------------ */
static bool t01(void)
{
    static run_ctx_t a;
    app_operation_t *A = NULL;
    job_arg_t arg = {0};
    pthread_t th;

    init_all();
    if (!start_op(&a, &A, 30000, "A")) {
        return false;
    }
    arg.op = A;
    hook_wait_for("trial_before_lock");
    if (!thread_start(&th, trial_store_thread, &arg, "trial_store")) {
        return false;
    }
    bool reached = hook_wait_reached(2000);
    (void)app_operation_cancel(A);
    hook_release();
    pthread_join(th, NULL);
    app_cmd_net_trial_snap_t ts = trial_snapshot();

    return reached && arg.store_result == APP_CMD_NET_TRIAL_STALE_JOB && !ts.valid;
}

static bool t02(void)
{
    static run_ctx_t a;
    static run_ctx_t b;
    app_operation_t *A = NULL;
    app_operation_t *B = NULL;
    job_arg_t arg = {0};
    pthread_t th;

    init_all();
    if (!start_op(&a, &A, 30000, "A")) {
        return false;
    }
    arg.op = A;
    hook_wait_for("trial_before_lock");
    if (!thread_start(&th, trial_store_thread, &arg, "trial_store")) {
        return false;
    }
    bool reached = hook_wait_reached(2000);
    (void)app_operation_cancel(A);
    if (!begin_job_only(&b, &B, 30000, "B")) {
        hook_release();
        pthread_join(th, NULL);
        return false;
    }
    hook_release();
    pthread_join(th, NULL);
    app_cmd_net_job_snap_t s = job_snapshot();

    return reached && arg.store_result == APP_CMD_NET_TRIAL_STALE_OP &&
           s.active && strcmp(s.operation_id, app_operation_id(B)) == 0;
}

static bool t03(void)
{
    static run_ctx_t a;
    static run_ctx_t b;
    app_operation_t *A = NULL;
    app_operation_t *B = NULL;
    job_arg_t arg = {0};
    pthread_t th;

    init_all();
    if (!start_op(&a, &A, 30000, "A")) {
        return false;
    }
    arg.op = A;
    arg.gen = a.gen;
    hook_wait_for("netcheck_before_lock");
    if (!thread_start(&th, netcheck_thread, &arg, "netcheck")) {
        return false;
    }
    bool reached = hook_wait_reached(2000);
    (void)app_operation_cancel(A);
    if (!begin_job_only(&b, &B, 30000, "B")) {
        hook_release();
        pthread_join(th, NULL);
        return false;
    }
    hook_release();
    pthread_join(th, NULL);
    app_cmd_net_job_snap_t s = job_snapshot();

    return reached && !arg.owned_result && s.active && s.netcheck_gen == 0;
}

static bool t04(void)
{
    static run_ctx_t a;
    static run_ctx_t b;
    app_operation_t *A = NULL;
    app_operation_t *B = NULL;
    job_arg_t arg = {0};
    pthread_t th;

    init_all();
    if (!start_op(&a, &A, 30000, "A")) {
        return false;
    }
    arg.op = A;
    arg.gen = a.gen;
    hook_wait_for("stages_before_lock");
    if (!thread_start(&th, stages_thread, &arg, "stages")) {
        return false;
    }
    bool reached = hook_wait_reached(2000);
    (void)app_operation_cancel(A);
    if (!begin_job_only(&b, &B, 30000, "B")) {
        hook_release();
        pthread_join(th, NULL);
        return false;
    }
    hook_release();
    pthread_join(th, NULL);
    app_cmd_net_job_snap_t s = job_snapshot();

    return reached && !arg.owned_result && s.active &&
           !s.st_wifi_connected && !s.st_ip_acquired &&
           !s.st_internet_verified && !s.st_mqtt_connected;
}

static bool t05(void)
{
    static run_ctx_t a;
    static run_ctx_t b;
    app_operation_t *A = NULL;
    app_operation_t *B = NULL;
    job_arg_t arg = {0};
    pthread_t th;

    init_all();
    if (!start_op(&a, &A, 30000, "A")) {
        return false;
    }
    arg.op = A;
    arg.gen = a.gen;
    hook_wait_for("clear_before_lock");
    if (!thread_start(&th, clear_thread, &arg, "clear")) {
        return false;
    }
    bool reached = hook_wait_reached(2000);
    (void)app_operation_cancel(A);
    if (!begin_job_only(&b, &B, 30000, "B")) {
        hook_release();
        pthread_join(th, NULL);
        return false;
    }
    hook_release();
    pthread_join(th, NULL);
    app_cmd_net_job_snap_t s = job_snapshot();

    return reached && !arg.owned_result && s.active &&
           strcmp(s.operation_id, app_operation_id(B)) == 0;
}

static bool t06(void)
{
    static run_ctx_t a;
    app_operation_t *A = NULL;
    cleanup_arg_t c1 = {0};
    cleanup_arg_t c2 = {0};
    pthread_t th1;
    pthread_t th2;

    init_all();
    if (!start_op(&a, &A, 30000, "A")) {
        return false;
    }
    c1.op = A;
    c2.op = A;
    hook_wait_for("cleanup_after_claim");
    if (!thread_start(&th1, cleanup_thread, &c1, "cleanup_pair-1")) {
        return false;
    }
    bool reached = hook_wait_reached(2000);
    if (!thread_start(&th2, cleanup_thread, &c2, "cleanup_pair-2")) {
        hook_release();
        pthread_join(th1, NULL);
        return false;
    }
    usleep(50000);
    hook_release();
    pthread_join(th1, NULL);
    pthread_join(th2, NULL);

    return reached && c1.result && c2.result &&
           job_test_rp_count() == 1 && job_test_nc_count() == 1 &&
           job_test_tc_count() == 1;
}

static bool t07(void)
{
    static run_ctx_t a;
    app_operation_t *A = NULL;
    cleanup_arg_t c1 = {0};
    cleanup_arg_t c2 = {0};

    init_all();
    if (!start_op(&a, &A, 30000, "A")) {
        return false;
    }
    job_test_set_cleanup_result(false);
    c1.op = A;
    c2.op = A;
    c1.result = app_cmd_net_cleanup_run(A, NULL);
    app_operation_cleanup_state_t st1 = claim_state(A, a.gen);
    c2.result = app_cmd_net_cleanup_run(A, NULL);

    return !c1.result && !c2.result && st1 == APP_OPERATION_CLEANUP_FAIL &&
           job_test_rp_count() == 1;
}

static bool t08(void)
{
    static run_ctx_t a;
    app_operation_t *A = NULL;
    cleanup_arg_t c1 = {0};
    cleanup_arg_t c2 = {0};
    pthread_t th1;
    pthread_t th2;

    init_all();
    if (!start_op(&a, &A, 30000, "A")) {
        return false;
    }
    c1.op = A;
    c2.op = A;
    hook_wait_for("cleanup_after_claim");
    if (!thread_start(&th1, cleanup_thread, &c1, "cleanup_pair-1")) {
        return false;
    }
    bool reached = hook_wait_reached(2000);
    if (!thread_start(&th2, cleanup_thread, &c2, "cleanup_pair-2")) {
        hook_release();
        pthread_join(th1, NULL);
        return false;
    }
    usleep(50000);
    hook_release();
    pthread_join(th1, NULL);
    pthread_join(th2, NULL);

    return reached && c1.result && c2.result && job_test_rp_count() == 1;
}

static int64_t mono_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static bool t09_common(bool measure)
{
    static run_ctx_t a;
    app_operation_t *A = NULL;
    cleanup_arg_t c1 = {0};
    pthread_t th1;
    int64_t t0;
    int64_t elapsed = 0;

    init_all();
    if (!start_op(&a, &A, 30000, "A")) {
        return false;
    }
    c1.op = A;
    hook_wait_for("cleanup_after_claim");
    if (!thread_start(&th1, cleanup_thread, &c1, "cleanup_single")) {
        return false;
    }
    if (!hook_wait_reached(2000)) {
        hook_release();
        pthread_join(th1, NULL);
        return false;
    }
    t0 = mono_ms();
    (void)app_operation_cancel(A);
    elapsed = mono_ms() - t0;

    app_operation_status_t st;
    bool got = app_operation_get_status(A, &st);
    bool state_ok = got && st.state == APP_OP_FAILED &&
                    st.error == APP_OPERATION_ERR_CLEANUP_FAILED;
    bool claim_running = claim_state(A, a.gen) == APP_OPERATION_CLEANUP_RUNNING;

    hook_release();
    pthread_join(th1, NULL);

    bool claim_ok = claim_state(A, a.gen) == APP_OPERATION_CLEANUP_OK;
    bool before_ok = g_before_state == (int)APP_OP_FAILED;
    bool rp_ok = job_test_rp_count() == 1;

    if (measure) {
        return state_ok && claim_running && claim_ok && before_ok && rp_ok &&
               elapsed >= 200 && elapsed <= 400;
    }
    return state_ok && claim_running && claim_ok && before_ok && rp_ok;
}

static bool g_expected;

static void mark_expected(void)
{
    g_expected = true;
}

static bool t09a(void)
{
    bool ok = t09_common(false);
    if (ok) {
        /* 语义不一致是冻结设计中的 EXPECTED 结果，不是普通 PASS。 */
        mark_expected();
    }
    return ok;
}

static bool t09b(void)
{
    return t09_common(true);
}

static bool t10(void)
{
    static run_ctx_t a;
    app_operation_t *A = NULL;
    cleanup_arg_t c1 = {0};
    pthread_t th1;

    init_all();
    if (!start_op(&a, &A, 30000, "A")) {
        return false;
    }
    c1.op = A;
    hook_wait_for("cleanup_after_claim");
    if (!thread_start(&th1, cleanup_thread, &c1, "cleanup_single")) {
        return false;
    }
    if (!hook_wait_reached(2000)) {
        return false;
    }
    (void)app_operation_cancel(A);
    app_operation_status_t st;
    bool state_ok = app_operation_get_status(A, &st) && st.state == APP_OP_FAILED &&
                    st.error == APP_OPERATION_ERR_CLEANUP_FAILED;
    bool running = claim_state(A, a.gen) == APP_OPERATION_CLEANUP_RUNNING;
    app_cmd_net_job_lock();
    app_cmd_net_job_unlock();
    /* 第一方在 cleanup_request 之前保持阻塞：等待方有界退出且不得代跑 RP。
     * 子进程退出即回收仍在 hook 上的第一方线程。 */
    return state_ok && running && job_test_rp_count() == 0;
}

static bool t11(void)
{
    static run_ctx_t a;
    static run_ctx_t b;
    app_operation_t *A = NULL;
    app_operation_t *B = NULL;

    init_all();
    if (!start_op(&a, &A, 30000, "A")) {
        return false;
    }
    (void)app_operation_cancel(A);
    if (!wait_op_state(A, APP_OP_CANCELLED, 2000)) {
        return false;
    }
    app_operation_cleanup_state_t before = claim_state(A, a.gen);
    app_operation_cleanup_complete(A, a.gen + 1, true);
    app_operation_cleanup_state_t after_bad_gen = claim_state(A, a.gen);
    if (!begin_job_only(&b, &B, 30000, "B")) {
        return false;
    }
    app_operation_cleanup_complete(A, a.gen, true);
    app_cmd_net_job_snap_t s = job_snapshot();

    return before == APP_OPERATION_CLEANUP_OK &&
           after_bad_gen == APP_OPERATION_CLEANUP_OK &&
           s.active && strcmp(s.operation_id, app_operation_id(B)) == 0;
}

static bool t12(void)
{
    static run_ctx_t a;
    static run_ctx_t e;
    app_operation_t *A = NULL;
    app_operation_t *E = NULL;

    init_all();
    if (!start_op(&a, &A, 30000, "A")) {
        return false;
    }
    (void)app_operation_cancel(A);
    if (!wait_op_state(A, APP_OP_CANCELLED, 2000) || job_test_rp_count() != 1) {
        return false;
    }
    if (!begin_job_only(&e, &E, 50, "E")) {
        return false;
    }
    bool expired = wait_op_state(E, APP_OP_EXPIRED, 5000);

    return expired && job_test_rp_count() == 2 && job_test_nc_count() == 2;
}

/* 注册表语义：幂等/冲突/容量/条件注销。只比较指针，不解引用 op。 */
static bool t13(void)
{
    static run_ctx_t ctxs[RUN_CTX_MAX];
    static run_ctx_t extra;
    app_operation_t *op = (app_operation_t *)(uintptr_t)0x1000;
    app_operation_t *other;

    init_all();
    if (run_ctx_register(op, &ctxs[0]) != RUN_CTX_REG_OK) {
        return false;
    }
    if (run_ctx_register(op, &ctxs[0]) != RUN_CTX_REG_IDEMPOTENT) {
        return false;
    }
    if (run_ctx_register(op, &extra) != RUN_CTX_REG_CONFLICT) {
        return false;
    }
    /* 错误 ctx 的条件注销不得删除既有映射。 */
    run_ctx_unregister(op, &extra);
    if (run_ctx_find(op, 0) != &ctxs[0]) {
        return false;
    }
    for (int i = 1; i < RUN_CTX_MAX; i++) {
        other = (app_operation_t *)(uintptr_t)(0x2000 + i);
        if (run_ctx_register(other, &ctxs[i]) != RUN_CTX_REG_OK) {
            return false;
        }
    }
    other = (app_operation_t *)(uintptr_t)0x3000;
    if (run_ctx_register(other, &extra) != RUN_CTX_REG_FULL) {
        return false;
    }
    /* 条件注销后空位可复用。 */
    run_ctx_unregister(op, &ctxs[0]);
    return run_ctx_register(other, &extra) == RUN_CTX_REG_OK;
}

/* 初始化失败路径：setclock / cond_init 失败必须返回 EINVAL 并清理 attr。 */
static bool t14(void)
{
    int err;
    int inits;
    int destroys;

    inits = g_ctx_attr_inits;
    destroys = g_ctx_attr_destroys;
    err = 0;
    if (run_ctx_cond_init_impl(1, &err) || err != EINVAL) {
        return false;
    }
    if (g_ctx_attr_inits != inits + 1 ||
        g_ctx_attr_destroys != destroys + 1) {
        return false;
    }

    inits = g_ctx_attr_inits;
    destroys = g_ctx_attr_destroys;
    err = 0;
    if (run_ctx_cond_init_impl(2, &err) || err != EINVAL) {
        return false;
    }
    return g_ctx_attr_inits == inits + 1 &&
           g_ctx_attr_destroys == destroys + 1;
}

/* ------------------------------------------------------------------ */
/* runner                                                              */
/* ------------------------------------------------------------------ */
typedef struct {
    const char *name;
    bool (*fn)(void);
} test_case_t;

#define CASE_TIMEOUT_MS 15000
typedef enum {
    CHILD_DONE = 0,
    CHILD_TIMEOUT,
    CHILD_ERROR,
} child_wait_result_t;

static child_wait_result_t wait_child(pid_t pid, int *status, int timeout_ms)
{
    int waited = 0;

    for (;;) {
        pid_t r = waitpid(pid, status, WNOHANG);

        if (r == pid) {
            return CHILD_DONE;
        }
        if (r < 0) {
            return CHILD_ERROR;
        }
        if (waited >= timeout_ms) {
            (void)kill(pid, SIGKILL);
            (void)waitpid(pid, status, 0);
            return CHILD_TIMEOUT;
        }
        usleep(10000);
        waited += 10;
    }
}

int main(void)
{
    static const test_case_t cases[] = {
        {"T01", t01}, {"T02", t02}, {"T03", t03}, {"T04", t04},
        {"T05", t05}, {"T06", t06}, {"T07", t07}, {"T08", t08},
        {"T09a", t09a}, {"T09b", t09b}, {"T10", t10}, {"T11", t11},
        {"T12", t12}, {"T13", t13}, {"T14", t14},
    };
    int failed = 0;

    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        pid_t pid = fork();
        if (pid == 0) {
            g_expected = false;
            bool ok = cases[i].fn();
            _exit(ok ? (g_expected ? 3 : 0) : 1);
        }
        if (pid < 0) {
            printf("%s FORK_FAIL\n", cases[i].name);
            failed++;
            continue;
        }
        int status = 0;
        child_wait_result_t wr = wait_child(pid, &status, CASE_TIMEOUT_MS);

        if (wr == CHILD_TIMEOUT) {
            printf("%s TIMEOUT\n", cases[i].name);
            failed++;
            continue;
        }
        if (wr == CHILD_ERROR) {
            printf("%s WAIT_FAIL\n", cases[i].name);
            failed++;
            continue;
        }
        if (WIFEXITED(status) && WEXITSTATUS(status) == 0) {
            printf("%s PASS\n", cases[i].name);
        } else if (WIFEXITED(status) && WEXITSTATUS(status) == 3) {
            printf("%s EXPECTED\n", cases[i].name);
        } else {
            printf("%s FAIL\n", cases[i].name);
            failed++;
        }
    }
    printf("summary: %d failed\n", failed);
    return failed == 0 ? 0 : 1;
}
