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

static cleanup_protection_evidence_t make_protection(
    cleanup_protection_state_t state, uint32_t auth_id, uint32_t commit_id)
{
    cleanup_protection_evidence_t evidence = {
        .protection_id = 1U,
        .required_scope = 101U,
        .state = state,
        .evidence_valid = true,
        .evidence_version = 1U,
        .release_authorization_id = auth_id,
        .release_commit_record_id = commit_id,
    };
    return evidence;
}

static void set_no_protection_for(uint32_t scope)
{
    cleanup_protection_evidence_t evidence =
        make_protection(CLEANUP_PROTECTION_NONE, 0U, 0U);

    evidence.required_scope = scope;
    CHECK(cleanup_obligation_set_protection_evidence(&evidence));
}

static void set_no_protection(void)
{
    set_no_protection_for(101U);
}

static cleanup_not_required_evidence_t make_not_required_evidence(uint32_t scope)
{
    cleanup_not_required_evidence_t evidence = {
        .scope = scope,
        .obligation_set_version = cleanup_obligation_set_version(),
        .inventory_version = APP_CLEANUP_INVENTORY_VERSION,
        .evidence_version = 1U,
        .authority_id = 1U,
        .evidence_valid = true,
    };
    return evidence;
}

static void setup(void)
{
    CHECK(cleanup_obligation_reset(101U, 7U, 1U));
    CHECK(cleanup_obligation_set_build_identity("test-build"));
    set_no_protection();
}

static void test_register_and_open_proof_blocks(void)
{
    cleanup_release_proof_t proof;
    cleanup_not_required_evidence_t evidence;
    uint32_t id = 0;

    setup();
    evidence = make_not_required_evidence(101U);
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
    CHECK(!cleanup_not_required_proof_build(&proof, &evidence));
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
    CHECK(a.namespace_epoch == 1U);
    CHECK(a.scope == 101U);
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

    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_RESOLVED);
    CHECK(proof.effect_count == 1U);
    CHECK(proof.effects[0].active == false);
    CHECK(proof.effects[0].result == CLEANUP_EFFECT_OK);
    CHECK(cleanup_release_proof_validate(&proof));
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
    CHECK(cleanup_effect_complete(&restart, CLEANUP_EFFECT_OK, false));

    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_EXECUTING);
    CHECK(!cleanup_release_proof_validate(&proof));

    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_NETCHECK_CANCEL,
                                        &netcheck));
    CHECK(cleanup_effect_begin(&netcheck, 1U));
    CHECK(cleanup_effect_complete(&netcheck, CLEANUP_EFFECT_OK, false));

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
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));

    CHECK(cleanup_obligation_set_build_identity("other-build"));
    CHECK(!cleanup_release_proof_validate(&proof));
    CHECK(cleanup_obligation_set_build_identity("test-build"));
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_not_required_requires_evidence(void)
{
    cleanup_release_proof_t proof;
    cleanup_not_required_evidence_t evidence;
    cleanup_not_required_evidence_t invalid;
    uint32_t id = 0;

    setup();
    evidence = make_not_required_evidence(101U);
    invalid = evidence;
    CHECK(!cleanup_not_required_proof_build(&proof, NULL));

    invalid.evidence_valid = false;
    CHECK(!cleanup_not_required_proof_build(&proof, &invalid));

    CHECK(cleanup_not_required_proof_build(&proof, &evidence));
    CHECK(proof.not_required == 1U);
    CHECK(cleanup_release_proof_validate(&proof));

    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(!cleanup_not_required_proof_build(&proof, &evidence));
    CHECK(!cleanup_release_proof_validate(&proof));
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

    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_RESOLVED);
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_protection_requires_evidence(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    cleanup_protection_evidence_t protection;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));

    protection = make_protection(CLEANUP_PROTECTION_REQUIRED, 0U, 0U);
    CHECK(cleanup_obligation_set_protection_evidence(&protection));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(!cleanup_release_proof_validate(&proof));

    protection = make_protection(CLEANUP_PROTECTION_RELEASED, 10U, 20U);
    CHECK(cleanup_obligation_set_protection_evidence(&protection));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));

    protection = make_protection(CLEANUP_PROTECTION_RELEASED, 0U, 0U);
    CHECK(cleanup_obligation_set_protection_evidence(&protection));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(!cleanup_release_proof_validate(&proof));

    protection = make_protection(CLEANUP_PROTECTION_UNKNOWN, 0U, 0U);
    CHECK(cleanup_obligation_set_protection_evidence(&protection));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(!cleanup_release_proof_validate(&proof));

    protection = make_protection(CLEANUP_PROTECTION_NONE, 0U, 0U);
    CHECK(cleanup_obligation_set_protection_evidence(&protection));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));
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
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));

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
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));
    CHECK(cleanup_release_proof_build(&proof));

    CHECK(cleanup_obligation_reset(202U, 8U, 2U));
    set_no_protection_for(202U);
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

    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));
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

    CHECK(cleanup_effect_complete(&restart, CLEANUP_EFFECT_OK, false));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_EXECUTING);
    CHECK(!cleanup_release_proof_validate(&proof));

    CHECK(cleanup_effect_begin(&netcheck, 1U));
    CHECK(cleanup_effect_complete(&netcheck, CLEANUP_EFFECT_OK, false));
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
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));
    CHECK(!cleanup_effect_begin(&effect, 1U));

    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));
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

static void test_namespace_mismatch_rejected(void)
{
    cleanup_effect_identity_t old_effect;
    cleanup_effect_identity_t new_effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &old_effect));

    CHECK(cleanup_obligation_reset(101U, 7U, 2U));
    set_no_protection();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(!cleanup_effect_begin(&old_effect, 1U));

    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, &new_effect));
    CHECK(new_effect.namespace_epoch == 2U);
    CHECK(cleanup_effect_begin(&new_effect, 1U));
    CHECK(cleanup_effect_complete(&new_effect, CLEANUP_EFFECT_OK, false));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_invalid_inputs(void)
{
    cleanup_effect_identity_t bad = {0};

    setup();
    CHECK(!cleanup_obligation_reset(0U, 0U, 0U));
    CHECK(!cleanup_obligation_register(CLEANUP_OBLIGATION_TYPE_COUNT,
                                      RESTART_BIT, NULL));
    CHECK(!cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      0U, NULL));
    CHECK(!cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      1U << CLEANUP_EFFECT_COUNT, NULL));
    CHECK(!cleanup_effect_identity_alloc(CLEANUP_EFFECT_COUNT, &bad));
    CHECK(!cleanup_effect_begin(&bad, 1U));
    CHECK(!cleanup_effect_complete(&bad, CLEANUP_EFFECT_OK, false));
    CHECK(!cleanup_obligation_set_protection_evidence(NULL));
    CHECK(!cleanup_obligation_mark_handoff_pending(0U));
    CHECK(!cleanup_obligation_mark_unknown(0U));
}

static void test_reset_clears_registry(void)
{
    cleanup_release_proof_t proof;
    cleanup_not_required_evidence_t evidence;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_obligation_count() == 1U);

    CHECK(cleanup_obligation_reset(303U, 9U, 1U));
    set_no_protection_for(303U);
    CHECK(cleanup_obligation_count() == 0U);
    CHECK(cleanup_obligation_set_version() == 0U);
    evidence = make_not_required_evidence(303U);
    CHECK(cleanup_not_required_proof_build(&proof, &evidence));
    CHECK(cleanup_release_proof_validate(&proof));
}

int main(void)
{
    test_register_and_open_proof_blocks();
    test_effect_identity_generation();
    test_single_effect_resolves();
    test_multi_effect_requires_all();
    test_failure_and_unknown();
    test_build_identity_mismatch();
    test_not_required_requires_evidence();
    test_handoff_pending();
    test_protection_requires_evidence();
    test_decision_generation_is_monotonic();
    test_scope_mismatch();
    test_shared_effect_covers_multiple();
    test_concurrent_effect_rejected();
    test_identity_replay_rejected();
    test_generation_wrap_rejected();
    test_namespace_mismatch_rejected();
    test_invalid_inputs();
    test_reset_clears_registry();

    printf("cleanup_obligation: %d passed, %d failed\n", g_pass, g_fail);
    return g_fail == 0 ? 0 : 1;
}
