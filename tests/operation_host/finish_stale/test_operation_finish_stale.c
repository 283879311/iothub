#define _GNU_SOURCE
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "operation.h"
#include "operation_state.h"
#include "rtos_shim.h"

static bool g_stale_called;
static int g_failures;

static pthread_mutex_t g_cb_m = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_cb_c = PTHREAD_COND_INITIALIZER;
static int g_cb_entered;
static int g_cb_release;

static void report(const char *name, bool cond, const char *detail)
{
    printf("%s=%s%s%s\n", name, cond ? "PASS" : "FAIL",
           detail != NULL ? " " : "", detail != NULL ? detail : "");
    if (!cond) {
        g_failures++;
    }
}

static esp_err_t fake_run_got_ip(app_operation_t *op, void *ctx)
{
    (void)ctx;
    return app_operation_set_state(op, APP_OP_GOT_IP, APP_OPERATION_ERR_NONE);
}

static bool fake_cleanup_ok(app_operation_t *op, void *ctx)
{
    (void)op;
    (void)ctx;
    return true;
}

static app_operation_cleanup_outcome_t fake_finish_stale(
    app_operation_t *op, void *ctx, app_operation_cleanup_policy_t policy,
    uint32_t expected_generation)
{
    (void)op;
    (void)ctx;
    (void)policy;
    (void)expected_generation;
    g_stale_called = true;
    return APP_OPERATION_CLEANUP_OUTCOME_STALE;
}

static app_operation_cleanup_outcome_t fake_finish_stale_blocking(
    app_operation_t *op, void *ctx, app_operation_cleanup_policy_t policy,
    uint32_t expected_generation)
{
    (void)op;
    (void)ctx;
    (void)policy;
    (void)expected_generation;

    pthread_mutex_lock(&g_cb_m);
    g_cb_entered = 1;
    pthread_cond_broadcast(&g_cb_c);
    while (!g_cb_release) {
        pthread_cond_wait(&g_cb_c, &g_cb_m);
    }
    pthread_mutex_unlock(&g_cb_m);
    g_stale_called = true;
    return APP_OPERATION_CLEANUP_OUTCOME_STALE;
}

typedef struct {
    app_operation_t *op;
    uint32_t generation;
    app_operation_finish_result_t result;
} finish_thread_arg_t;

static void *finish_thread(void *p)
{
    finish_thread_arg_t *a = (finish_thread_arg_t *)p;

    a->result = app_operation_request_finish(a->op, a->generation, APP_OP_EXPIRED,
                                             APP_OPERATION_ERR_TIMEOUT,
                                             APP_OPERATION_CLEANUP_REQUIRED);
    return NULL;
}

static bool wait_state(app_operation_t *op, app_op_state_t want, int timeout_ms)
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

static bool finish_cancel_no_resource(app_operation_t *op)
{
    app_operation_status_t st;

    if (!app_operation_get_status(op, &st)) {
        return false;
    }
    return app_operation_request_finish(op, st.generation, APP_OP_CANCELLED,
                                        APP_OPERATION_ERR_CANCELLED,
                                        APP_OPERATION_CLEANUP_NO_RESOURCE_RELEASE) ==
           APP_OPERATION_FINISH_DONE;
}

int main(void)
{
    app_operation_t *op1 = NULL;
    app_operation_t *op2 = NULL;
    app_operation_t *op3 = NULL;
    app_operation_t *op4 = NULL;
    app_operation_t *op5 = NULL;
    app_operation_t *op6 = NULL;
    app_operation_t *op7 = NULL;
    app_operation_status_t st;
    app_operation_finish_result_t fr;
    uint32_t old_generation = 0;
    esp_err_t start_rc;

    if (app_operation_init() != ESP_OK) {
        printf("RESULT: FAIL init\n");
        return 1;
    }
    /* Keep terminal_ms distinguishable from the zero-initialized field. */
    op_test_advance_us(1000000);

    start_rc = app_operation_start_with_finish(
        APP_OPERATION_OWNER_BLE, "finish-stale", 20000, 200,
        fake_run_got_ip, fake_cleanup_ok, fake_finish_stale, NULL, &op1);
    report("START_OP1", start_rc == ESP_OK && op1 != NULL, NULL);
    if (start_rc != ESP_OK || op1 == NULL) {
        printf("RESULT: FAIL start\n");
        return 1;
    }
    report("OP1_GOT_IP", wait_state(op1, APP_OP_GOT_IP, 2000), NULL);
    if (!app_operation_get_status(op1, &st)) {
        printf("RESULT: FAIL status\n");
        return 1;
    }
    old_generation = st.generation;

    fr = app_operation_request_finish(op1, old_generation, APP_OP_EXPIRED,
                                      APP_OPERATION_ERR_TIMEOUT,
                                      APP_OPERATION_CLEANUP_REQUIRED);
    printf("FINISH_RESULT=%d STALE_CALLED=%d\n", (int)fr, g_stale_called);
    report("FINISH_STALE", fr == APP_OPERATION_FINISH_STALE && g_stale_called, NULL);

    if (!app_operation_get_status(op1, &st)) {
        printf("RESULT: FAIL status-after-stale\n");
        return 1;
    }
    printf("STATE_AFTER_STALE=%d ERROR_AFTER_STALE=%d DEADLINE=%lld TERMINAL=%lld\n",
           (int)st.state, (int)st.error, (long long)st.deadline_ms,
           (long long)st.terminal_ms);
    report("STATE_TERMINAL", st.state == APP_OP_FAILED, NULL);
    report("ERROR_CLEANUP_FAILED", st.error == APP_OPERATION_ERR_CLEANUP_FAILED, NULL);
    report("DEADLINE_CLEARED", st.deadline_ms == 0, NULL);
    report("TERMINAL_TIME_SET", st.terminal_ms != 0, NULL);

    fr = app_operation_request_finish(op1, old_generation, APP_OP_EXPIRED,
                                      APP_OPERATION_ERR_TIMEOUT,
                                      APP_OPERATION_CLEANUP_REQUIRED);
    printf("SECOND_FINISH=%d\n", (int)fr);
    report("SECOND_FINISH_REJECTED", fr == APP_OPERATION_FINISH_REJECTED, NULL);

    esp_err_t cancel_rc = app_operation_cancel(op1);
    printf("CANCEL_RC=%d\n", (int)cancel_rc);
    report("CANCEL_REJECTED", cancel_rc == ESP_ERR_INVALID_STATE, NULL);

    esp_err_t set_rc = app_operation_set_state(op1, APP_OP_FAILED,
                                               APP_OPERATION_ERR_INTERNAL);
    printf("SET_STATE_RC=%d\n", (int)set_rc);
    report("SET_STATE_REJECTED", set_rc == ESP_ERR_INVALID_STATE, NULL);

    app_operation_cleanup_complete(op1, old_generation, true);
    if (app_operation_get_status(op1, &st)) {
        report("CLEANUP_COMPLETE_NO_REVIVE", st.state == APP_OP_FAILED, NULL);
    } else {
        report("CLEANUP_COMPLETE_NO_REVIVE", false, NULL);
    }

    start_rc = app_operation_start(APP_OPERATION_OWNER_BLE, "after-stale",
                                   20000, 300000, fake_run_got_ip,
                                   fake_cleanup_ok, NULL, &op2);
    printf("NEW_START_RC=%d\n", (int)start_rc);
    report("NEW_START_ALLOWED", start_rc == ESP_OK && op2 != NULL, NULL);
    if (start_rc != ESP_OK || op2 == NULL) {
        printf("RESULT: %s (%d failures)\n", g_failures == 0 ? "PASS" : "FAIL",
               g_failures);
        return g_failures == 0 ? 0 : 1;
    }
    report("OP2_GOT_IP", wait_state(op2, APP_OP_GOT_IP, 2000), NULL);
    report("OP2_FINISH", finish_cancel_no_resource(op2), NULL);

    start_rc = app_operation_start(APP_OPERATION_OWNER_BLE, "fill-3",
                                   20000, 300000, fake_run_got_ip,
                                   fake_cleanup_ok, NULL, &op3);
    report("START_OP3", start_rc == ESP_OK && op3 != NULL, NULL);
    if (start_rc == ESP_OK && op3 != NULL) {
        report("OP3_GOT_IP", wait_state(op3, APP_OP_GOT_IP, 2000), NULL);
        report("OP3_FINISH", finish_cancel_no_resource(op3), NULL);
    }

    start_rc = app_operation_start(APP_OPERATION_OWNER_BLE, "fill-4",
                                   20000, 300000, fake_run_got_ip,
                                   fake_cleanup_ok, NULL, &op4);
    report("START_OP4", start_rc == ESP_OK && op4 != NULL, NULL);
    if (start_rc == ESP_OK && op4 != NULL) {
        report("OP4_GOT_IP", wait_state(op4, APP_OP_GOT_IP, 2000), NULL);
        report("OP4_FINISH", finish_cancel_no_resource(op4), NULL);
    }

    /* All four slots are now terminal records. Next start must reclaim the
     * oldest (op1) slot and bump its generation. */
    start_rc = app_operation_start(APP_OPERATION_OWNER_BLE, "reuse-slot",
                                   20000, 300000, fake_run_got_ip,
                                   fake_cleanup_ok, NULL, &op5);
    report("START_OP5_REUSE", start_rc == ESP_OK && op5 != NULL, NULL);
    if (start_rc == ESP_OK && op5 != NULL) {
        report("OP5_GOT_IP", wait_state(op5, APP_OP_GOT_IP, 2000), NULL);
        if (app_operation_get_status(op5, &st)) {
            printf("OP5_GENERATION=%u OLD_GENERATION=%u\n",
                   (unsigned)st.generation, (unsigned)old_generation);
            report("GENERATION_BUMPED", st.generation != old_generation, NULL);
        } else {
            report("GENERATION_BUMPED", false, NULL);
        }

        /* Old handle points at the reused slot but carries the old generation.
         * It must be rejected without touching the new operation. */
        fr = app_operation_request_finish(op1, old_generation, APP_OP_CANCELLED,
                                          APP_OPERATION_ERR_CANCELLED,
                                          APP_OPERATION_CLEANUP_NO_RESOURCE_RELEASE);
        printf("STALE_HANDLE_FINISH=%d\n", (int)fr);
        report("STALE_HANDLE_REJECTED", fr == APP_OPERATION_FINISH_STALE, NULL);
        if (app_operation_get_status(op5, &st)) {
            printf("OP5_AFTER_STALE_HANDLE=%d ERROR=%d\n", (int)st.state, (int)st.error);
            report("OP5_NOT_OVERWRITTEN",
                   st.state == APP_OP_GOT_IP && st.error == APP_OPERATION_ERR_NONE,
                   NULL);
        } else {
            report("OP5_NOT_OVERWRITTEN", false, NULL);
        }
        report("OP5_FINISH", finish_cancel_no_resource(op5), NULL);
    }

    /* Concurrent finish window: the STALE callback is blocked after
     * finish_registered/expiring are set. start/cancel/set_state must all be
     * rejected while it is in flight. */
    if (op5 != NULL) {
        pthread_t th;
        finish_thread_arg_t farg;
        struct timespec ts;
        bool entered = false;

        pthread_mutex_lock(&g_cb_m);
        g_cb_entered = 0;
        g_cb_release = 0;
        pthread_mutex_unlock(&g_cb_m);

        start_rc = app_operation_start_with_finish(
            APP_OPERATION_OWNER_BLE, "callback-window", 20000, 300000,
            fake_run_got_ip, fake_cleanup_ok, fake_finish_stale_blocking,
            NULL, &op6);
        report("START_OP6", start_rc == ESP_OK && op6 != NULL, NULL);
        if (start_rc == ESP_OK && op6 != NULL &&
            wait_state(op6, APP_OP_GOT_IP, 2000) &&
            app_operation_get_status(op6, &st)) {
            farg.op = op6;
            farg.generation = st.generation;
            farg.result = APP_OPERATION_FINISH_REJECTED;
            if (pthread_create(&th, NULL, finish_thread, &farg) != 0) {
                report("CALLBACK_WINDOW_THREAD", false, NULL);
            } else {
                clock_gettime(CLOCK_REALTIME, &ts);
                ts.tv_sec += 2;
                pthread_mutex_lock(&g_cb_m);
                while (!g_cb_entered) {
                    if (pthread_cond_timedwait(&g_cb_c, &g_cb_m, &ts) != 0) {
                        break;
                    }
                }
                entered = g_cb_entered != 0;
                pthread_mutex_unlock(&g_cb_m);
                report("CALLBACK_WINDOW_ENTERED", entered, NULL);

                if (entered) {
                    report("CALLBACK_WINDOW_START_BLOCKED",
                           app_operation_start(APP_OPERATION_OWNER_BLE, "blocked-start",
                                               20000, 300000, fake_run_got_ip,
                                               fake_cleanup_ok, NULL, &op7) ==
                               ESP_ERR_INVALID_STATE,
                           NULL);
                    report("CALLBACK_WINDOW_CANCEL_BLOCKED",
                           app_operation_cancel(op6) == ESP_ERR_INVALID_STATE, NULL);
                    report("CALLBACK_WINDOW_SET_STATE_BLOCKED",
                           app_operation_set_state(op6, APP_OP_FAILED,
                                                   APP_OPERATION_ERR_INTERNAL) ==
                               ESP_ERR_INVALID_STATE,
                           NULL);
                    if (app_operation_get_status(op6, &st)) {
                        report("CALLBACK_WINDOW_STILL_GOT_IP",
                               st.state == APP_OP_GOT_IP &&
                                   st.error == APP_OPERATION_ERR_NONE,
                               NULL);
                    } else {
                        report("CALLBACK_WINDOW_STILL_GOT_IP", false, NULL);
                    }
                }

                pthread_mutex_lock(&g_cb_m);
                g_cb_release = 1;
                pthread_cond_broadcast(&g_cb_c);
                pthread_mutex_unlock(&g_cb_m);
                pthread_join(th, NULL);
                report("CALLBACK_WINDOW_STALE", farg.result == APP_OPERATION_FINISH_STALE,
                       NULL);
                if (app_operation_get_status(op6, &st)) {
                    printf("OP6_AFTER_CALLBACK=%d ERROR=%d\n", (int)st.state,
                           (int)st.error);
                    report("CALLBACK_WINDOW_CONVERGED",
                           st.state == APP_OP_FAILED &&
                               st.error == APP_OPERATION_ERR_CLEANUP_FAILED,
                           NULL);
                } else {
                    report("CALLBACK_WINDOW_CONVERGED", false, NULL);
                }
            }
        } else {
            report("START_OP6", false, NULL);
        }
    }

    printf("RESULT: %s (%d failures)\n", g_failures == 0 ? "PASS" : "FAIL",
           g_failures);
    return g_failures == 0 ? 0 : 1;
}
