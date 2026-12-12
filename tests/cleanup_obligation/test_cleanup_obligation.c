/* Cleanup obligation registry / release proof host tests. */

#include <stdio.h>

#include "cleanup_obligation.h"

static int g_pass;
static int g_fail;

#define CHECK(cond)                                                          \
    do {                                                                     \
        if (cond) {                                                          \
            g_pass++;                                                        \
        } else {                                                             \
            g_fail++;                                                        \
            printf("  FAIL  %s:%d  %s\n", __FILE__, __LINE__, #cond);        \
        }                                                                    \
    } while (0)

#define RESTART_BIT (1U << CLEANUP_EFFECT_RESTART)
#define NETCHECK_BIT (1U << CLEANUP_EFFECT_NETCHECK_CANCEL)

static uint32_t g_namespace;
static uint32_t g_scope;
static uint32_t g_operation;

static cleanup_protection_evidence_t make_protection(
    uint32_t scope, cleanup_protection_state_t state,
    uint32_t auth_id, uint32_t commit_id)
{
    cleanup_protection_evidence_t evidence = {
        .namespace_epoch = g_namespace,
        .operation_generation = g_operation,
        .protection_id = 1U,
        .required_scope = scope,
        .released_scope = state == CLEANUP_PROTECTION_RELEASED ? scope : 0U,
        .state = state,
        .evidence_valid = true,
        .evidence_version = 1U,
        .release_authorization_id = auth_id,
        .release_commit_record_id = commit_id,
    };
    return evidence;
}

static uint32_t register_protection(uint32_t scope,
                                    cleanup_protection_state_t state,
                                    uint32_t auth_id, uint32_t commit_id)
{
    cleanup_protection_evidence_t evidence =
        make_protection(scope, state, auth_id, commit_id);

    CHECK(cleanup_obligation_register_protection_evidence(&evidence));
    CHECK(cleanup_obligation_use_protection_evidence(evidence.evidence_id));
    return evidence.evidence_id;
}

static cleanup_not_required_evidence_t make_not_required(uint32_t scope)
{
    cleanup_not_required_evidence_t evidence = {
        .namespace_epoch = g_namespace,
        .operation_generation = g_operation,
        .scope = scope,
        .obligation_set_version = cleanup_obligation_set_version(),
        .inventory_version = APP_CLEANUP_INVENTORY_VERSION,
        .evidence_version = 1U,
        .authority_id = 1U,
        .evidence_valid = true,
    };
    return evidence;
}

static uint32_t register_not_required(uint32_t scope)
{
    cleanup_not_required_evidence_t evidence = make_not_required(scope);

    CHECK(cleanup_obligation_register_not_required_evidence(&evidence));
    return evidence.evidence_id;
}

static void setup(void)
{
    g_namespace++;
    g_scope = 101U;
    g_operation = 7U;
    CHECK(cleanup_obligation_reset(g_scope, g_operation, g_namespace, true));
    CHECK(cleanup_obligation_set_build_identity("test-build"));
    (void)register_protection(g_scope, CLEANUP_PROTECTION_NONE, 0U, 0U);
}

static void test_register_and_open_proof_blocks(void)
{
    cleanup_release_proof_t proof;
    uint32_t evidence_id;
    uint32_t id = 0;

    setup();
    evidence_id = register_not_required(101U);
    CHECK(cleanup_obligation_count() == 0U);
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_TRIAL_JOB,
                                      RESTART_BIT, &id));
    CHECK(id == 1U);
    CHECK(cleanup_obligation_count() == 1U);
    CHECK(cleanup_obligation_set_version() > 0U);

    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligation_count == 1U);
    CHECK(proof.obligations[0].state == CLEANUP_OBL_OPEN);
    CHECK(!cleanup_release_proof_validate(&proof));
    CHECK(!cleanup_not_required_proof_build(&proof, evidence_id));
}

static void test_effect_identity_generation(void)
{
    cleanup_effect_identity_t a;
    cleanup_effect_identity_t b;
    cleanup_effect_identity_t c;

    setup();
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &a));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &b));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_NETCHECK_CANCEL, &c));
    CHECK(a.type == CLEANUP_EFFECT_RESTART);
    CHECK(a.namespace_epoch == g_namespace);
    CHECK(a.operation_generation == g_operation);
    CHECK(a.scope == g_scope);
    CHECK(a.generation != 0U);
    CHECK(b.generation > a.generation);
    CHECK(c.generation != 0U);
    CHECK(!cleanup_effect_identity_alloc(CLEANUP_EFFECT_COUNT, &c));
}

static void test_single_effect_resolves(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_TRIAL_JOB,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));

    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_CLAIMED);
    CHECK(!cleanup_release_proof_validate(&proof));

    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, true));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_RESOLVED);
    CHECK(proof.effect_count == 1U);
    CHECK(proof.effects[0].active == false);
    CHECK(proof.effects[0].result == CLEANUP_EFFECT_OK);
    CHECK(proof.effects[0].evidence_valid == true);
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_effect_ok_without_evidence_fails_closed(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_UNKNOWN);
    CHECK(!cleanup_release_proof_validate(&proof));
}

static void test_multi_effect_requires_all(void)
{
    cleanup_effect_identity_t restart;
    cleanup_effect_identity_t netcheck;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_EFFECT_RESULT,
                                      RESTART_BIT | NETCHECK_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &restart));
    CHECK(cleanup_effect_begin(&restart, 1U));
    CHECK(cleanup_effect_complete(&restart, CLEANUP_EFFECT_OK, true));

    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_EXECUTING);
    CHECK(!cleanup_release_proof_validate(&proof));

    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_NETCHECK_CANCEL,
                                        &netcheck));
    CHECK(cleanup_effect_begin(&netcheck, 1U));
    CHECK(cleanup_effect_complete(&netcheck, CLEANUP_EFFECT_OK, true));

    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_RESOLVED);
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_failure_and_unknown(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_FAIL, true));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state ==
          CLEANUP_OBL_ABANDONED_WITH_EVIDENCE);
    CHECK(!cleanup_release_proof_validate(&proof));

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_FAIL, false));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_UNKNOWN);
    CHECK(!cleanup_release_proof_validate(&proof));

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_UNKNOWN, false));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_UNKNOWN);
    CHECK(!cleanup_release_proof_validate(&proof));
}

static void test_build_identity_mismatch(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, true));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));

    CHECK(!cleanup_obligation_set_build_identity("other-build"));
    CHECK(cleanup_release_proof_validate(&proof));
    CHECK(cleanup_obligation_set_build_identity("test-build"));
    CHECK(cleanup_release_proof_validate(&proof));

    g_namespace++;
    CHECK(cleanup_obligation_reset(g_scope, g_operation, g_namespace, true));
    CHECK(cleanup_obligation_set_build_identity("other-build"));
    CHECK(!cleanup_release_proof_validate(&proof));
}

static void test_not_required_requires_registered_evidence(void)
{
    cleanup_release_proof_t proof;
    uint32_t evidence_id;
    uint32_t id = 0;

    setup();
    CHECK(!cleanup_not_required_proof_build(&proof, 0U));

    evidence_id = register_not_required(101U);
    CHECK(cleanup_not_required_proof_build(&proof, evidence_id));
    CHECK(proof.not_required == 1U);
    CHECK(cleanup_release_proof_validate(&proof));

    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(!cleanup_not_required_proof_build(&proof, evidence_id));
    CHECK(!cleanup_release_proof_validate(&proof));
}

static void test_not_required_evidence_replay_rejected(void)
{
    cleanup_release_proof_t proof;
    uint32_t evidence_id;

    setup();
    evidence_id = register_not_required(101U);

    g_namespace++;
    CHECK(cleanup_obligation_reset(g_scope, g_operation, g_namespace, true));
    (void)register_protection(g_scope, CLEANUP_PROTECTION_NONE, 0U, 0U);
    CHECK(!cleanup_not_required_proof_build(&proof, evidence_id));
}

static void test_handoff_pending(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_obligation_mark_handoff_pending(id));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_HANDOFF_PENDING);
    CHECK(!cleanup_release_proof_validate(&proof));

    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_EXECUTING);
    CHECK(!cleanup_release_proof_validate(&proof));

    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, true));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_RESOLVED);
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_protection_requires_registered_evidence(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, true));

    (void)register_protection(101U, CLEANUP_PROTECTION_REQUIRED, 0U, 0U);
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(!cleanup_release_proof_validate(&proof));

    (void)register_protection(101U, CLEANUP_PROTECTION_RELEASED, 10U, 20U);
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));

    (void)register_protection(101U, CLEANUP_PROTECTION_RELEASED, 0U, 0U);
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(!cleanup_release_proof_validate(&proof));

    (void)register_protection(101U, CLEANUP_PROTECTION_UNKNOWN, 0U, 0U);
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(!cleanup_release_proof_validate(&proof));

    (void)register_protection(101U, CLEANUP_PROTECTION_NONE, 0U, 0U);
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_protection_evidence_replay_rejected(void)
{
    cleanup_protection_evidence_t evidence;
    uint32_t evidence_id;

    setup();
    evidence = make_protection(101U, CLEANUP_PROTECTION_NONE, 0U, 0U);
    CHECK(cleanup_obligation_register_protection_evidence(&evidence));
    evidence_id = evidence.evidence_id;

    g_namespace++;
    CHECK(cleanup_obligation_reset(g_scope, g_operation, g_namespace, true));
    CHECK(!cleanup_obligation_use_protection_evidence(evidence_id));
}

static void test_decision_generation_is_monotonic(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, true));

    CHECK(cleanup_obligation_commit_decision(5U));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));

    CHECK(cleanup_obligation_commit_decision(6U));
    CHECK(!cleanup_release_proof_validate(&proof));
    CHECK(!cleanup_obligation_commit_decision(5U));
    CHECK(!cleanup_obligation_commit_decision(0U));
}

static void test_scope_mismatch(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, true));
    CHECK(cleanup_release_proof_build(&proof));

    g_scope = 202U;
    g_operation = 8U;
    g_namespace++;
    CHECK(cleanup_obligation_reset(g_scope, g_operation, g_namespace, true));
    CHECK(cleanup_obligation_set_build_identity("test-build"));
    (void)register_protection(g_scope, CLEANUP_PROTECTION_NONE, 0U, 0U);
    CHECK(!cleanup_release_proof_validate(&proof));
}

static void test_shared_effect_covers_multiple(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id1 = 0;
    uint32_t id2 = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id1));
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id2));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 0x3U));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_CLAIMED);
    CHECK(proof.obligations[1].state == CLEANUP_OBL_CLAIMED);
    CHECK(!cleanup_release_proof_validate(&proof));

    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, true));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_RESOLVED);
    CHECK(proof.obligations[1].state == CLEANUP_OBL_RESOLVED);
    CHECK(proof.effect_count == 1U);
    CHECK(proof.effects[0].covered_obligation_mask == 0x3U);
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_concurrent_effect_rejected(void)
{
    cleanup_effect_identity_t restart;
    cleanup_effect_identity_t netcheck;
    cleanup_effect_identity_t restart2;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_EFFECT_RESULT,
                                      RESTART_BIT | NETCHECK_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &restart));
    CHECK(cleanup_effect_begin(&restart, 1U));

    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_NETCHECK_CANCEL,
                                        &netcheck));
    CHECK(!cleanup_effect_begin(&netcheck, 1U));

    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &restart2));
    CHECK(!cleanup_effect_begin(&restart2, 1U));

    CHECK(cleanup_effect_complete(&restart, CLEANUP_EFFECT_OK, true));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_EXECUTING);
    CHECK(!cleanup_release_proof_validate(&proof));

    CHECK(cleanup_effect_begin(&netcheck, 1U));
    CHECK(cleanup_effect_complete(&netcheck, CLEANUP_EFFECT_OK, true));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_RESOLVED);
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_identity_replay_rejected(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(!cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, true));
    CHECK(!cleanup_effect_begin(&effect, 1U));

    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_operation_generation_mismatch_rejected(void)
{
    cleanup_effect_identity_t old_effect;
    cleanup_effect_identity_t new_effect;
    cleanup_effect_identity_t wrong_effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &old_effect));

    g_operation = 8U;
    g_namespace++;
    CHECK(cleanup_obligation_reset(g_scope, g_operation, g_namespace, true));
    CHECK(cleanup_obligation_set_build_identity("test-build"));
    (void)register_protection(g_scope, CLEANUP_PROTECTION_NONE, 0U, 0U);
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(!cleanup_effect_begin(&old_effect, 1U));

    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &new_effect));
    CHECK(new_effect.operation_generation == 8U);
    wrong_effect = new_effect;
    wrong_effect.operation_generation = 7U;
    CHECK(!cleanup_effect_begin(&wrong_effect, 1U));
    CHECK(cleanup_effect_begin(&new_effect, 1U));
    CHECK(cleanup_effect_complete(&new_effect, CLEANUP_EFFECT_OK, true));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_namespace_is_monotonic(void)
{
    uint32_t old_namespace;

    setup();
    old_namespace = g_namespace;

    CHECK(cleanup_obligation_reset(g_scope, g_operation, old_namespace + 1U, true));
    CHECK(!cleanup_obligation_reset(g_scope, g_operation, old_namespace, true));
    CHECK(!cleanup_obligation_reset(g_scope, g_operation, old_namespace + 1U, true));
    CHECK(cleanup_obligation_reset(g_scope, g_operation, old_namespace + 2U, true));

    g_namespace = old_namespace + 2U;
    (void)register_protection(g_scope, CLEANUP_PROTECTION_NONE, 0U, 0U);
}

static void test_generation_wrap_rejected(void)
{
    cleanup_effect_identity_t effect;

    setup();
    cleanup_obligation_test_set_effect_generation(CLEANUP_EFFECT_SCAN_STOP,
                                                  UINT32_MAX);
    CHECK(!cleanup_effect_identity_alloc(CLEANUP_EFFECT_SCAN_STOP, &effect));
    cleanup_obligation_test_set_effect_generation(CLEANUP_EFFECT_SCAN_STOP, 0U);
}

static void test_set_version_overflow_rejected(void)
{
    setup();
    cleanup_obligation_test_set_set_version(UINT32_MAX);
    CHECK(!cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                       RESTART_BIT, NULL));
}

static void test_same_namespace_reset_rejected(void)
{
    setup();
    CHECK(!cleanup_obligation_reset(g_scope, g_operation, g_namespace, true));
}

static void test_build_identity_required_after_reset(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t old_proof;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, true));
    CHECK(cleanup_release_proof_build(&old_proof));
    CHECK(cleanup_release_proof_validate(&old_proof));

    g_namespace++;
    CHECK(cleanup_obligation_reset(g_scope, g_operation, g_namespace, true));
    (void)register_protection(g_scope, CLEANUP_PROTECTION_NONE, 0U, 0U);
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, true));

    CHECK(!cleanup_release_proof_build(&proof));
    CHECK(cleanup_obligation_set_build_identity("test-build"));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));
    CHECK(!cleanup_release_proof_validate(&old_proof));
}

static void test_untrusted_namespace_rejected(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, true));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));

    CHECK(!cleanup_obligation_reset(g_scope, g_operation,
                                    g_namespace + 1U, false));
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_evidence_capacity_fails_closed(void)
{
    cleanup_protection_evidence_t extra;
    uint8_t i;

    setup();
    for (i = 0; i < APP_CLEANUP_MAX_EVIDENCE - 1U; i++) {
        cleanup_protection_evidence_t evidence =
            make_protection(101U, CLEANUP_PROTECTION_NONE, 0U, 0U);
        CHECK(cleanup_obligation_register_protection_evidence(&evidence));
    }
    extra = make_protection(101U, CLEANUP_PROTECTION_NONE, 0U, 0U);
    CHECK(!cleanup_obligation_register_protection_evidence(&extra));
}

static void test_effect_history_capacity_fails_closed(void)
{
    cleanup_effect_identity_t extra;
    uint8_t i;

    setup();
    for (i = 0; i < APP_CLEANUP_MAX_OBLIGATIONS; i++) {
        cleanup_effect_identity_t effect;
        uint32_t id = 0;

        CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_EFFECT_RESULT,
                                          RESTART_BIT | NETCHECK_BIT, &id));
        CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
        CHECK(cleanup_effect_begin(&effect, 1U << i));
        CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, true));
    }

    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_NETCHECK_CANCEL,
                                        &extra));
    CHECK(!cleanup_effect_begin(&extra, 1U));
}

static void test_invalid_inputs(void)
{
    cleanup_effect_identity_t bad = {0};

    setup();
    CHECK(!cleanup_obligation_reset(0U, 0U, 0U, false));
    CHECK(!cleanup_obligation_register(CLEANUP_OBLIGATION_TYPE_COUNT,
                                      RESTART_BIT, NULL));
    CHECK(!cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      0U, NULL));
    CHECK(!cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      1U << CLEANUP_EFFECT_COUNT, NULL));
    CHECK(!cleanup_effect_identity_alloc(CLEANUP_EFFECT_COUNT, &bad));
    CHECK(!cleanup_effect_begin(&bad, 1U));
    CHECK(!cleanup_effect_complete(&bad, CLEANUP_EFFECT_OK, false));
    CHECK(!cleanup_obligation_register_not_required_evidence(NULL));
    CHECK(!cleanup_obligation_register_protection_evidence(NULL));
    CHECK(!cleanup_obligation_use_protection_evidence(0U));
    CHECK(!cleanup_obligation_mark_handoff_pending(0U));
    CHECK(!cleanup_obligation_mark_unknown(0U));
}

static void test_reset_clears_registry(void)
{
    cleanup_release_proof_t proof;
    uint32_t evidence_id;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_obligation_count() == 1U);

    g_scope = 303U;
    g_operation = 9U;
    g_namespace++;
    CHECK(cleanup_obligation_reset(g_scope, g_operation, g_namespace, true));
    CHECK(cleanup_obligation_set_build_identity("test-build"));
    (void)register_protection(g_scope, CLEANUP_PROTECTION_NONE, 0U, 0U);
    CHECK(cleanup_obligation_count() == 0U);
    CHECK(cleanup_obligation_set_version() == 0U);
    evidence_id = register_not_required(303U);
    CHECK(cleanup_not_required_proof_build(&proof, evidence_id));
    CHECK(cleanup_release_proof_validate(&proof));
}

int main(void)
{
    test_register_and_open_proof_blocks();
    test_effect_identity_generation();
    test_single_effect_resolves();
    test_effect_ok_without_evidence_fails_closed();
    test_multi_effect_requires_all();
    test_failure_and_unknown();
    test_build_identity_mismatch();
    test_not_required_requires_registered_evidence();
    test_not_required_evidence_replay_rejected();
    test_handoff_pending();
    test_protection_requires_registered_evidence();
    test_protection_evidence_replay_rejected();
    test_decision_generation_is_monotonic();
    test_scope_mismatch();
    test_shared_effect_covers_multiple();
    test_concurrent_effect_rejected();
    test_identity_replay_rejected();
    test_operation_generation_mismatch_rejected();
    test_namespace_is_monotonic();
    test_generation_wrap_rejected();
    test_set_version_overflow_rejected();
    test_same_namespace_reset_rejected();
    test_build_identity_required_after_reset();
    test_untrusted_namespace_rejected();
    test_evidence_capacity_fails_closed();
    test_effect_history_capacity_fails_closed();
    test_invalid_inputs();
    test_reset_clears_registry();

    printf("cleanup_obligation: %d passed, %d failed\n", g_pass, g_fail);
    return g_fail == 0 ? 0 : 1;
}
