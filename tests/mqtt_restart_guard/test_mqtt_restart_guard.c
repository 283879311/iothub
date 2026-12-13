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

int main(void)
{
    test_concurrent_create();
    test_create_failure_then_retry();
    test_existing_reuse();
    printf("RESULT: %s (%d failures)\n",
           g_failures == 0 ? "PASS" : "FAIL", g_failures);
    return g_failures == 0 ? 0 : 1;
}
