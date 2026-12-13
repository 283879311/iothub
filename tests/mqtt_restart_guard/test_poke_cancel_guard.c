/* Host model for poke-only MQTT restart cancellation.
 *
 * Design: docs/design/CMD/C15-2_poke_restart取消设计_2026-12-13.md
 *
 * The production worker commits a queued restart without checking whether it
 * is still needed.  netcheck pokes a restart during the MQTT grace window;
 * if MQTT connects before the commit, the queued restart still rebuilds the
 * client (observed ~1.1 s churn on 65D8, 2026-12-13).
 *
 * This model proves the intended protocol before any production change:
 *   - restart requests carry POKE < ENSURE < FORCED intent, max wins;
 *   - commit skips POKE while connected, keeps the intent sticky so queued
 *     duplicate notifications skip again;
 *   - ENSURE/FORCED are never skipped;
 *   - defer keeps the merged pending intent and reschedules with it.
 * It does not exercise production code; source guards come with the patch.
 */
#define _GNU_SOURCE
#include <pthread.h>
#include <stdbool.h>
#include <stdio.h>

typedef enum {
    INTENT_NONE = 0,
    INTENT_POKE = 1,
    INTENT_ENSURE = 2,
    INTENT_FORCED = 3,
} intent_t;

static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_barrier_t g_barrier;

static intent_t g_intent;
static intent_t g_pending_intent;
static bool g_deferred;
static bool g_pending;
static bool g_connected;
static bool g_poke_queued;
static bool g_pending_poke;
static bool g_active;
static unsigned g_step;
static int g_apply_count;
static int g_skip_count;
static int g_schedule_count;
static int g_notify_count;
static int g_failures;

static void report(const char *name, bool ok)
{
    printf("%s=%s\n", name, ok ? "PASS" : "FAIL");
    if (!ok) {
        g_failures++;
    }
}

static void reset_state(void)
{
    pthread_mutex_lock(&g_lock);
    g_intent = INTENT_NONE;
    g_pending_intent = INTENT_NONE;
    g_deferred = false;
    g_pending = false;
    g_connected = false;
    g_poke_queued = false;
    g_pending_poke = false;
    g_active = false;
    g_step = 0;
    g_apply_count = 0;
    g_skip_count = 0;
    g_schedule_count = 0;
    g_notify_count = 0;
    pthread_mutex_unlock(&g_lock);
}

static void schedule(intent_t intent)
{
    pthread_mutex_lock(&g_lock);
    if (intent > g_intent) {
        g_intent = intent;
    }
    if (intent == INTENT_POKE) {
        g_poke_queued = true;
    }
    if (g_deferred) {
        g_pending = true;
        if (intent > g_pending_intent) {
            g_pending_intent = intent;
        }
        if (intent == INTENT_POKE) {
            g_pending_poke = true;
        }
    }
    g_notify_count++;
    pthread_mutex_unlock(&g_lock);
}

static void poke(void)
{
    g_step = 0;   /* production poke zeroes the backoff before scheduling */
    schedule(INTENT_POKE);
}

static void connected(void)
{
    pthread_mutex_lock(&g_lock);
    g_connected = true;
    g_step = 0;
    pthread_mutex_unlock(&g_lock);
}

static void disconnected(void)
{
    pthread_mutex_lock(&g_lock);
    g_connected = false;
    pthread_mutex_unlock(&g_lock);
}

static bool defer_begin(void)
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

static void defer_end(void)
{
    bool pending = false;
    bool pending_poke = false;
    intent_t pending_intent = INTENT_NONE;

    pthread_mutex_lock(&g_lock);
    if (g_deferred) {
        g_deferred = false;
        pending = g_pending;
        pending_intent = g_pending_intent;
        pending_poke = g_pending_poke;
        g_pending = false;
        g_pending_intent = INTENT_NONE;
        g_pending_poke = false;
    }
    pthread_mutex_unlock(&g_lock);
    if (pending) {
        g_schedule_count++;
        if (pending_poke) {
            g_poke_queued = true;
        }
        schedule(pending_intent);
    }
}

/* Returns true when apply was committed, false on defer/skip. */
static bool commit(void)
{
    bool committed = true;

    pthread_mutex_lock(&g_lock);
    if (g_deferred) {
        g_pending = true;
        if (g_intent > g_pending_intent) {
            g_pending_intent = g_intent;
        }
        if (g_poke_queued) {
            g_pending_poke = true;
        }
        committed = false;
    } else if (g_connected && g_poke_queued && g_intent < INTENT_ENSURE) {
        /* Sticky POKE: queued duplicate notifications skip again instead of
         * rebuilding; a disconnect or intent escalation bypasses the skip. */
        g_step = 0;
        g_skip_count++;
        committed = false;
    } else {
        g_intent = INTENT_NONE;
        g_active = true;
        g_apply_count++;
        committed = true;
    }
    pthread_mutex_unlock(&g_lock);
    return committed;
}

static void test_poke_skip_when_connected(void)
{
    reset_state();
    poke();
    connected();
    pthread_mutex_lock(&g_lock);
    g_step = 3;   /* prove the skip resets the backoff, not only the poke did */
    pthread_mutex_unlock(&g_lock);

    report("POKE_SKIP_NO_APPLY", !commit());
    pthread_mutex_lock(&g_lock);
    report("POKE_SKIP_COUNT", g_skip_count == 1);
    report("POKE_SKIP_STEP_ZERO", g_step == 0);
    report("POKE_SKIP_INTENT_STICKY", g_intent == INTENT_POKE);
    report("POKE_SKIP_APPLY_ZERO", g_apply_count == 0);
    pthread_mutex_unlock(&g_lock);
}

static void test_poke_apply_when_disconnected(void)
{
    reset_state();
    poke();

    report("POKE_OFFLINE_COMMIT", commit());
    report("POKE_OFFLINE_APPLY", g_apply_count == 1);
    report("POKE_OFFLINE_INTENT_CLEARED", g_intent == INTENT_NONE);
}

static void test_forced_apply_when_connected(void)
{
    reset_state();
    schedule(INTENT_FORCED);
    connected();

    report("FORCED_CONNECTED_COMMIT", commit());
    report("FORCED_CONNECTED_APPLY", g_apply_count == 1);
    report("FORCED_CONNECTED_NOT_SKIPPED", g_skip_count == 0);
}

static void test_ensure_apply_when_connected(void)
{
    reset_state();
    schedule(INTENT_ENSURE);
    connected();

    report("ENSURE_CONNECTED_COMMIT", commit());
    report("ENSURE_CONNECTED_APPLY", g_apply_count == 1);
}

static void test_poke_escalation(void)
{
    reset_state();
    poke();
    schedule(INTENT_FORCED);
    connected();
    report("ESCALATE_FORCED_COMMIT", commit());
    report("ESCALATE_FORCED_APPLY", g_apply_count == 1);

    reset_state();
    poke();
    schedule(INTENT_ENSURE);
    connected();
    report("ESCALATE_ENSURE_COMMIT", commit());
    report("ESCALATE_ENSURE_APPLY", g_apply_count == 1);
}

static void test_poke_disconnect_after_skip(void)
{
    reset_state();
    poke();
    connected();
    report("POKE_DOWN_SKIP", !commit());
    disconnected();
    report("POKE_DOWN_COMMIT", commit());
    report("POKE_DOWN_APPLY", g_apply_count == 1);
}

static void test_poke_coalesce(void)
{
    reset_state();
    poke();
    poke();
    connected();

    report("POKE_COALESCE_FIRST", !commit());
    report("POKE_COALESCE_SECOND", !commit());
    report("POKE_COALESCE_SKIPS", g_skip_count == 2);
    report("POKE_COALESCE_NO_APPLY", g_apply_count == 0);
}

static void test_defer_poke_handoff(void)
{
    reset_state();
    poke();
    report("DEFER_POKE_BEGIN", defer_begin());
    report("DEFER_POKE_COMMIT_PENDING", !commit());
    pthread_mutex_lock(&g_lock);
    report("DEFER_POKE_PENDING", g_pending);
    report("DEFER_POKE_PENDING_INTENT", g_pending_intent == INTENT_POKE);
    pthread_mutex_unlock(&g_lock);

    defer_end();
    pthread_mutex_lock(&g_lock);
    report("DEFER_POKE_RESCHEDULED", g_schedule_count == 1);
    report("DEFER_POKE_INTENT_RETAINED", g_intent == INTENT_POKE);
    pthread_mutex_unlock(&g_lock);
    connected();
    report("DEFER_POKE_SKIP_AFTER_END", !commit());
    report("DEFER_POKE_NO_APPLY", g_apply_count == 0);
}

static void test_defer_forced_handoff(void)
{
    reset_state();
    schedule(INTENT_FORCED);
    report("DEFER_FORCED_BEGIN", defer_begin());
    report("DEFER_FORCED_COMMIT_PENDING", !commit());
    pthread_mutex_lock(&g_lock);
    report("DEFER_FORCED_PENDING_INTENT", g_pending_intent == INTENT_FORCED);
    pthread_mutex_unlock(&g_lock);

    defer_end();
    pthread_mutex_lock(&g_lock);
    report("DEFER_FORCED_RESCHEDULED", g_schedule_count == 1);
    pthread_mutex_unlock(&g_lock);
    connected();
    report("DEFER_FORCED_COMMIT_APPLY", commit());
    report("DEFER_FORCED_APPLY", g_apply_count == 1);
}

static void test_defer_merge_max_intent(void)
{
    reset_state();
    poke();
    defer_begin();
    schedule(INTENT_FORCED);
    (void)commit();   /* deferred: merges FORCED */
    defer_end();

    pthread_mutex_lock(&g_lock);
    report("DEFER_MERGE_FORCED_WINS", g_intent == INTENT_FORCED);
    pthread_mutex_unlock(&g_lock);
    connected();
    report("DEFER_MERGE_COMMIT_APPLY", commit());
    report("DEFER_MERGE_APPLY", g_apply_count == 1);
}

struct race_result {
    bool did;
};

static void *forced_worker(void *arg)
{
    struct race_result *result = arg;

    (void)pthread_barrier_wait(&g_barrier);
    schedule(INTENT_FORCED);
    result->did = true;
    return NULL;
}

static void *commit_worker(void *arg)
{
    struct race_result *result = arg;

    (void)pthread_barrier_wait(&g_barrier);
    result->did = commit();
    return NULL;
}

static void test_poke_merged_with_ensure(void)
{
    reset_state();
    schedule(INTENT_ENSURE);
    poke();              /* merges into ENSURE and queues a second notify */
    connected();

    report("MERGED_ENSURE_APPLY", commit());     /* ENSURE wins */
    report("MERGED_POKE_SKIP", !commit());       /* queued poke notify */
    report("MERGED_APPLY_ONCE", g_apply_count == 1);
}

static void test_concurrent_forced_commit(void)
{
    pthread_t f;
    pthread_t c;
    struct race_result rf = {false};
    struct race_result rc = {false};
    int applies;

    reset_state();
    poke();
    connected();
    if (pthread_barrier_init(&g_barrier, NULL, 3) != 0) {
        report("RACE_BARRIER_INIT", false);
        return;
    }
    pthread_create(&f, NULL, forced_worker, &rf);
    pthread_create(&c, NULL, commit_worker, &rc);
    (void)pthread_barrier_wait(&g_barrier);
    pthread_join(f, NULL);
    pthread_join(c, NULL);
    pthread_barrier_destroy(&g_barrier);

    if (!rc.did) {
        /* Commit lost to the poke skip: the FORCED notification queued by
         * the other thread must still produce exactly one restart. */
        (void)commit();
    }
    pthread_mutex_lock(&g_lock);
    applies = g_apply_count;
    pthread_mutex_unlock(&g_lock);
    report("RACE_FORCED_REGISTERED", rf.did);
    report("RACE_FORCED_NOT_LOST", applies == 1);
    report("RACE_FORCED_SINGLE_APPLY", applies == 1);
}

int main(void)
{
    test_poke_skip_when_connected();
    test_poke_apply_when_disconnected();
    test_forced_apply_when_connected();
    test_ensure_apply_when_connected();
    test_poke_escalation();
    test_poke_disconnect_after_skip();
    test_poke_coalesce();
    test_defer_poke_handoff();
    test_defer_forced_handoff();
    test_defer_merge_max_intent();
    test_poke_merged_with_ensure();
    test_concurrent_forced_commit();
    printf("RESULT: %s (%d failures)\n",
           g_failures == 0 ? "PASS" : "FAIL", g_failures);
    return g_failures == 0 ? 0 : 1;
}
