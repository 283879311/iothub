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

static void setup(void)
{
    cleanup_obligation_reset(101U, 7U);
    CHECK(cleanup_obligation_set_build_identity("test-build"));
}

static void test_register_and_open_proof_blocks(void)
{
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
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
    CHECK(!cleanup_not_required_proof_build(&proof));
}

static void test_effect_identity_generation(void)
{
    cleanup_effect_identity_t a;
    cleanup_effect_identity_t b;
    cleanup_effect_identity_t c;

    setup();
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, 42U, &a));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, 42U, &b));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_NETCHECK_CANCEL,
                                        42U, &c));
    CHECK(a.type == CLEANUP_EFFECT_RESTART);
    CHECK(a.scope == 42U);
    CHECK(a.generation != 0U);
    CHECK(b.generation > a.generation);
    CHECK(c.generation != 0U);
    CHECK(!cleanup_effect_identity_alloc(CLEANUP_EFFECT_COUNT, 42U, &c));
}

static void test_single_effect_resolves(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_TRIAL_JOB,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, 7U, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));

    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_CLAIMED);
    CHECK(!cleanup_release_proof_validate(&proof));

    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_RESOLVED);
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
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, 7U,
                                        &restart));
    CHECK(cleanup_effect_begin(&restart, 1U));
    CHECK(cleanup_effect_complete(&restart, CLEANUP_EFFECT_OK, false));

    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_EXECUTING);
    CHECK(!cleanup_release_proof_validate(&proof));

    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_NETCHECK_CANCEL,
                                        7U, &netcheck));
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
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, 7U, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_FAIL, true));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state ==
          CLEANUP_OBL_ABANDONED_WITH_EVIDENCE);
    CHECK(!cleanup_release_proof_validate(&proof));

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, 7U, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_FAIL, false));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_UNKNOWN);
    CHECK(!cleanup_release_proof_validate(&proof));

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, 7U, &effect));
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
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, 7U, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));

    CHECK(cleanup_obligation_set_build_identity("other-build"));
    CHECK(!cleanup_release_proof_validate(&proof));
    CHECK(cleanup_obligation_set_build_identity("test-build"));
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_not_required_proof(void)
{
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_not_required_proof_build(&proof));
    CHECK(proof.not_required == 1U);
    CHECK(cleanup_release_proof_validate(&proof));

    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(!cleanup_not_required_proof_build(&proof));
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

    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, 7U, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_EXECUTING);
    CHECK(!cleanup_release_proof_validate(&proof));

    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_RESOLVED);
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_protection_blocks_release(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, 7U, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));

    cleanup_obligation_set_protection_state(CLEANUP_PROTECTION_REQUIRED);
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(!cleanup_release_proof_validate(&proof));

    cleanup_obligation_set_protection_state(CLEANUP_PROTECTION_RELEASED);
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));

    cleanup_obligation_set_protection_state(CLEANUP_PROTECTION_UNKNOWN);
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(!cleanup_release_proof_validate(&proof));

    cleanup_obligation_set_protection_state(CLEANUP_PROTECTION_NONE);
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_decision_generation(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, 7U, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));

    cleanup_obligation_set_decision_generation(5U);
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(cleanup_release_proof_validate(&proof));

    cleanup_obligation_set_decision_generation(6U);
    CHECK(!cleanup_release_proof_validate(&proof));
}

static void test_scope_mismatch(void)
{
    cleanup_effect_identity_t effect;
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, 7U, &effect));
    CHECK(cleanup_effect_begin(&effect, 1U));
    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));
    CHECK(cleanup_release_proof_build(&proof));

    cleanup_obligation_reset(202U, 8U);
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
    CHECK(cleanup_effect_identity_alloc(CLEANUP_EFFECT_RESTART, 7U, &effect));
    CHECK(cleanup_effect_begin(&effect, 0x3U));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_CLAIMED);
    CHECK(proof.obligations[1].state == CLEANUP_OBL_CLAIMED);
    CHECK(!cleanup_release_proof_validate(&proof));

    CHECK(cleanup_effect_complete(&effect, CLEANUP_EFFECT_OK, false));
    CHECK(cleanup_release_proof_build(&proof));
    CHECK(proof.obligations[0].state == CLEANUP_OBL_RESOLVED);
    CHECK(proof.obligations[1].state == CLEANUP_OBL_RESOLVED);
    CHECK(cleanup_release_proof_validate(&proof));
}

static void test_invalid_inputs(void)
{
    cleanup_effect_identity_t bad = {0U, 0U, 0U};

    setup();
    CHECK(!cleanup_obligation_register(CLEANUP_OBLIGATION_TYPE_COUNT,
                                      RESTART_BIT, NULL));
    CHECK(!cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      0U, NULL));
    CHECK(!cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      1U << CLEANUP_EFFECT_COUNT, NULL));
    CHECK(!cleanup_effect_identity_alloc(CLEANUP_EFFECT_COUNT, 1U, &bad));
    CHECK(!cleanup_effect_begin(&bad, 1U));
    CHECK(!cleanup_effect_complete(&bad, CLEANUP_EFFECT_OK, false));
    CHECK(!cleanup_obligation_mark_handoff_pending(0U));
    CHECK(!cleanup_obligation_mark_unknown(0U));
}

static void test_reset_clears_registry(void)
{
    cleanup_release_proof_t proof;
    uint32_t id = 0;

    setup();
    CHECK(cleanup_obligation_register(CLEANUP_OBLIGATION_GENERIC,
                                      RESTART_BIT, &id));
    CHECK(cleanup_obligation_count() == 1U);

    cleanup_obligation_reset(303U, 9U);
    CHECK(cleanup_obligation_count() == 0U);
    CHECK(cleanup_obligation_set_version() == 0U);
    CHECK(cleanup_not_required_proof_build(&proof));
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
    test_not_required_proof();
    test_handoff_pending();
    test_protection_blocks_release();
    test_decision_generation();
    test_scope_mismatch();
    test_shared_effect_covers_multiple();
    test_invalid_inputs();
    test_reset_clears_registry();

    printf("cleanup_obligation: %d passed, %d failed\n", g_pass, g_fail);
    return g_fail == 0 ? 0 : 1;
}
