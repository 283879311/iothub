#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#include "operation.h"
#include "operation_state.h"
#include "rtos_shim.h"

static int g_failures;

static void report(const char *name, bool ok)
{
    printf("%s=%s\n", name, ok ? "PASS" : "FAIL");
    if (!ok) {
        g_failures++;
    }
}

static esp_err_t fake_run(app_operation_t *op, void *ctx)
{
    (void)op;
    (void)ctx;
    return ESP_OK;
}

int main(void)
{
    app_operation_t *op = NULL;
    app_operation_t *op_after = NULL;
    esp_err_t rc;

    if (app_operation_init() != ESP_OK) {
        printf("RESULT: FAIL init\n");
        return 1;
    }

    /* MQTT restart active: the operation must be rejected before slot use. */
    op_test_set_defer_begin_result(ESP_ERR_INVALID_STATE);
    rc = app_operation_start(APP_OPERATION_OWNER_BLE, "defer-busy",
                             20000, 300000, fake_run, NULL, NULL, &op);
    report("DEFER_ACTIVE_REJECTED", rc == ESP_ERR_INVALID_STATE && op == NULL);
    report("DEFER_ACTIVE_NO_OPERATION",
           app_operation_find_by_key(APP_OPERATION_OWNER_BLE, "defer-busy") == NULL);
    report("DEFER_BEGIN_ATTEMPTED", op_test_defer_begin_count() == 1);
    report("DEFER_END_NOT_CALLED", op_test_defer_end_count() == 0);

    /* After the restart window, the same start path must create an operation. */
    op_test_set_defer_begin_result(ESP_OK);
    rc = app_operation_start(APP_OPERATION_OWNER_BLE, "defer-released",
                             20000, 300000, fake_run, NULL, NULL, &op_after);
    report("DEFER_RELEASED_ACCEPTED", rc == ESP_OK && op_after != NULL);
    report("DEFER_RELEASED_OPERATION_FOUND",
           op_after != NULL &&
               app_operation_find_by_key(APP_OPERATION_OWNER_BLE, "defer-released") != NULL);
    report("DEFER_BEGIN_COUNT", op_test_defer_begin_count() == 2);

    printf("RESULT: %s (%d failures)\n", g_failures == 0 ? "PASS" : "FAIL",
           g_failures);
    return g_failures == 0 ? 0 : 1;
}
