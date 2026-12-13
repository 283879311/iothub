/* Host model for the MQTT restart single-flight protocol.
 *
 * The production scheduler holds app_mqtt_lock across check/create/register.
 * This test uses the same protocol with a pthread mutex and fake task API to
 * prove concurrent callers cannot create two workers.  test_source_guard.py
 * separately checks that main/mqtt.c keeps the create/register inside that
 * critical section.
 */
#define _GNU_SOURCE
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdio.h>
#include <time.h>

static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_barrier_t g_start_barrier;

static void *g_handle;
static int g_create_count;
static atomic_int g_notify_count;
static bool g_fail_next_create;
static bool g_active;
static bool g_deferred;
static bool g_pending;
static int g_schedule_count;

static int g_failures;

static void report(const char *name, bool ok)
{
    printf("%s=%s\n", name, ok ? "PASS" : "FAIL");
    if (!ok) {
        g_failures++;
    }
}

static void *fake_task_create(void)
{
    g_create_count++;
    if (g_fail_next_create) {
        return NULL;
    }
    return (void *)0x1000;
}

static bool schedule_restart(void)
{
    void *handle;

    pthread_mutex_lock(&g_lock);
    handle = g_handle;
    if (handle != NULL) {
        pthread_mutex_unlock(&g_lock);
        atomic_fetch_add_explicit(&g_notify_count, 1, memory_order_relaxed);
        return true;
    }
    handle = fake_task_create();
    if (handle == NULL) {
        pthread_mutex_unlock(&g_lock);
        return false;
    }
    g_handle = handle;
    pthread_mutex_unlock(&g_lock);
    g_notify_count++;
    return true;
}

static void reset_state(void)
{
    pthread_mutex_lock(&g_lock);
    g_handle = NULL;
    g_create_count = 0;
    atomic_store_explicit(&g_notify_count, 0, memory_order_relaxed);
    g_fail_next_create = false;
    g_active = false;
    g_deferred = false;
    g_pending = false;
    g_schedule_count = 0;
    pthread_mutex_unlock(&g_lock);
}

static void wait_for_start(void)
{
    (void)pthread_barrier_wait(&g_start_barrier);
}

struct result {
    bool ok;
};

static void *worker(void *arg)
{
    struct result *result = arg;

    wait_for_start();
    result->ok = schedule_restart();
    return NULL;
}

static void test_concurrent_create(void)
{
    pthread_t a;
    pthread_t b;
    struct result ra = {false};
    struct result rb = {false};

    reset_state();
    if (pthread_barrier_init(&g_start_barrier, NULL, 3) != 0) {
        report("CONCURRENT_BARRIER_INIT", false);
        return;
    }
    pthread_create(&a, NULL, worker, &ra);
    pthread_create(&b, NULL, worker, &rb);
    (void)pthread_barrier_wait(&g_start_barrier);
    pthread_join(a, NULL);
    pthread_join(b, NULL);
    pthread_barrier_destroy(&g_start_barrier);

    report("CONCURRENT_BOTH_TRUE", ra.ok && rb.ok);
    report("CONCURRENT_ONE_CREATE", g_create_count == 1);
    report("CONCURRENT_TWO_NOTIFY", atomic_load_explicit(&g_notify_count, memory_order_relaxed) == 2);
    report("CONCURRENT_SHARED_HANDLE", g_handle == (void *)0x1000);
}

static void test_create_failure_then_retry(void)
{
    reset_state();
    g_fail_next_create = true;
    report("FAIL_FIRST_FALSE", !schedule_restart());
    report("FAIL_FIRST_COUNT", g_create_count == 1 && g_handle == NULL);
    g_fail_next_create = false;
    report("RETRY_TRUE", schedule_restart());
    report("RETRY_COUNT", g_create_count == 2 && g_handle == (void *)0x1000);
}

static void test_existing_reuse(void)
{
    reset_state();
    g_handle = (void *)0x2000;
    report("REUSE_TRUE", schedule_restart());
    report("REUSE_NO_CREATE", g_create_count == 0);
    report("REUSE_NOTIFY", atomic_load_explicit(&g_notify_count, memory_order_relaxed) == 1);
}

static bool fake_defer_begin(void)
{
    bool ok;

    pthread_mutex_lock(&g_lock);
    ok = !g_active;
    if (ok) {
        g_deferred = true;
    }
    pthread_mutex_unlock(&g_lock);
    return ok;
}

static bool fake_worker_commit(void)
{
    bool committed;

    pthread_mutex_lock(&g_lock);
    if (g_deferred) {
        g_pending = true;
        committed = false;
    } else {
        g_active = true;
        committed = true;
    }
    pthread_mutex_unlock(&g_lock);
    return committed;
}

static void fake_worker_release(void)
{
    pthread_mutex_lock(&g_lock);
    g_active = false;
    pthread_mutex_unlock(&g_lock);
}

static void test_defer_before_commit(void)
{
    reset_state();
    report("DEFER_FIRST_BEGIN", fake_defer_begin());
    report("DEFER_FIRST_WORKER_SKIPS", !fake_worker_commit());
    report("DEFER_FIRST_PENDING", g_pending);
    report("DEFER_FIRST_NO_ACTIVE", !g_active);
}

static void test_active_before_defer(void)
{
    reset_state();
    report("ACTIVE_FIRST_COMMIT", fake_worker_commit());
    report("ACTIVE_FIRST_DEFER_BUSY", !fake_defer_begin());
    report("ACTIVE_FIRST_ACTIVE", g_active);
    report("ACTIVE_FIRST_NOT_DEFERRED", !g_deferred);
    fake_worker_release();
}

struct handoff_result {
    bool ok;
};

static void *defer_worker(void *arg)
{
    struct handoff_result *result = arg;

    (void)pthread_barrier_wait(&g_start_barrier);
    result->ok = fake_defer_begin();
    return NULL;
}

static void *commit_worker(void *arg)
{
    struct handoff_result *result = arg;

    (void)pthread_barrier_wait(&g_start_barrier);
    result->ok = fake_worker_commit();
    return NULL;
}

static bool fake_fast_defer(void)
{
    bool deferred;

    pthread_mutex_lock(&g_lock);
    deferred = g_deferred;
    if (deferred) {
        g_pending = true;
    }
    pthread_mutex_unlock(&g_lock);
    return deferred;
}

static void fake_defer_end(void)
{
    bool pending = false;

    pthread_mutex_lock(&g_lock);
    if (g_deferred) {
        g_deferred = false;
        pending = g_pending;
        g_pending = false;
    }
    pthread_mutex_unlock(&g_lock);
    if (pending) {
        g_schedule_count++;
    }
}

static void test_fast_defer_atomic(void)
{
    reset_state();
    g_deferred = true;
    report("FAST_DEFER_TRUE", fake_fast_defer());
    report("FAST_DEFER_PENDING", g_pending);
    fake_defer_end();
    report("FAST_DEFER_SCHEDULED", g_schedule_count == 1);
    report("FAST_DEFER_PENDING_CLEARED", !g_pending);
}

static void *fast_worker(void *arg)
{
    struct handoff_result *result = arg;

    (void)pthread_barrier_wait(&g_start_barrier);
    result->ok = fake_fast_defer();
    return NULL;
}

static void *end_worker(void *arg)
{
    (void)arg;
    (void)pthread_barrier_wait(&g_start_barrier);
    fake_defer_end();
    return NULL;
}

static void test_fast_defer_concurrent_end(void)
{
    pthread_t f;
    pthread_t e;
    struct handoff_result rf = {false};
    bool scheduled;

    reset_state();
    g_deferred = true;
    if (pthread_barrier_init(&g_start_barrier, NULL, 3) != 0) {
        report("FAST_HANDOFF_BARRIER_INIT", false);
        return;
    }
    pthread_create(&f, NULL, fast_worker, &rf);
    pthread_create(&e, NULL, end_worker, NULL);
    (void)pthread_barrier_wait(&g_start_barrier);
    pthread_join(f, NULL);
    pthread_join(e, NULL);
    pthread_barrier_destroy(&g_start_barrier);
    pthread_mutex_lock(&g_lock);
    scheduled = g_schedule_count == 1;
    pthread_mutex_unlock(&g_lock);

    report("FAST_HANDOFF_NO_LOST_PENDING",
           !rf.ok || scheduled);
    report("FAST_HANDOFF_PENDING_CLEARED", !g_pending);
}

static void test_concurrent_handoff(void)
{
    pthread_t d;
    pthread_t c;
    struct handoff_result rd = {false};
    struct handoff_result rc = {false};
    bool active;
    bool deferred;
    bool pending;

    reset_state();
    if (pthread_barrier_init(&g_start_barrier, NULL, 3) != 0) {
        report("HANDOFF_BARRIER_INIT", false);
        return;
    }
    pthread_create(&d, NULL, defer_worker, &rd);
    pthread_create(&c, NULL, commit_worker, &rc);
    (void)pthread_barrier_wait(&g_start_barrier);
    pthread_join(d, NULL);
    pthread_join(c, NULL);
    pthread_barrier_destroy(&g_start_barrier);
    pthread_mutex_lock(&g_lock);
    active = g_active;
    deferred = g_deferred;
    pending = g_pending;
    pthread_mutex_unlock(&g_lock);

    report("HANDOFF_EXCLUSIVE", !(active && deferred));
    report("HANDOFF_ONE_WINNER", rd.ok != rc.ok);
    report("HANDOFF_DEFER_WIN_PENDING", !(rd.ok && !rc.ok) || pending);
    report("HANDOFF_ACTIVE_WIN_DEFER_BUSY", !(rc.ok && !rd.ok) || !deferred);
    if (active) {
        fake_worker_release();
    }
}

int main(void)
{
    test_concurrent_create();
    test_create_failure_then_retry();
    test_existing_reuse();
    test_defer_before_commit();
    test_active_before_defer();
    test_concurrent_handoff();
    test_fast_defer_atomic();
    test_fast_defer_concurrent_end();
    printf("RESULT: %s (%d failures)\n",
           g_failures == 0 ? "PASS" : "FAIL", g_failures);
    return g_failures == 0 ? 0 : 1;
}
