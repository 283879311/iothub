#include "cleanup_obligation.h"

#include <string.h>

#define CLEANUP_VERSION_RESERVE \
    (2U * APP_CLEANUP_MAX_OBLIGATIONS + APP_CLEANUP_MAX_EFFECTS)

static struct {
    uint32_t scope;
    uint32_t operation_generation;
    uint32_t namespace_epoch;
    uint32_t obligation_set_version;
    uint32_t decision_generation;
    cleanup_protection_evidence_t protection;
    uint8_t obligation_count;
    cleanup_obligation_record_t obligations[APP_CLEANUP_MAX_OBLIGATIONS];
    uint8_t effect_count;   /* history count, including active records */
    cleanup_effect_record_t effects[APP_CLEANUP_MAX_EFFECTS];
} s_state;

static cleanup_not_required_evidence_t
    s_not_required_evidence[APP_CLEANUP_MAX_EVIDENCE];
static uint8_t s_not_required_evidence_count;
static cleanup_protection_evidence_t
    s_protection_evidence[APP_CLEANUP_MAX_EVIDENCE];
static uint8_t s_protection_evidence_count;
static uint32_t s_next_evidence_id;

/* Effect generations are intentionally not reset with the registry: an effect
 * identity is never reused within a namespace. A higher namespace epoch starts
 * a fresh generation space because the epoch is part of the identity. */
static uint32_t s_effect_generation[CLEANUP_EFFECT_COUNT];
static uint32_t s_effect_completed[CLEANUP_EFFECT_COUNT];
static uint32_t s_namespace_epoch;
static bool s_namespace_valid;
static bool s_build_identity_set;
static char s_build_identity[APP_CLEANUP_BUILD_IDENTITY_LEN];

static bool obligation_is_terminal(cleanup_obligation_state_t state)
{
    return state == CLEANUP_OBL_RESOLVED ||
           state == CLEANUP_OBL_UNKNOWN ||
           state == CLEANUP_OBL_ABANDONED_WITH_EVIDENCE;
}

static bool version_has_headroom(void)
{
    return s_state.obligation_set_version <
           UINT32_MAX - CLEANUP_VERSION_RESERVE;
}

static cleanup_obligation_record_t *find_obligation(uint32_t obligation_id)
{
    if (obligation_id == 0U || obligation_id > s_state.obligation_count) {
        return NULL;
    }
    return &s_state.obligations[obligation_id - 1U];
}

static bool effect_identity_equal(const cleanup_effect_identity_t *a,
                                  const cleanup_effect_identity_t *b)
{
    return a->namespace_epoch == b->namespace_epoch &&
           a->operation_generation == b->operation_generation &&
           a->scope == b->scope &&
           a->type == b->type &&
           a->generation == b->generation;
}

static cleanup_effect_record_t *find_effect(
    const cleanup_effect_identity_t *identity)
{
    uint8_t i;

    for (i = 0; i < s_state.effect_count; i++) {
        if (effect_identity_equal(&s_state.effects[i].identity, identity)) {
            return &s_state.effects[i];
        }
    }
    return NULL;
}

static bool effect_type_active(cleanup_effect_type_t type)
{
    uint8_t i;

    for (i = 0; i < s_state.effect_count; i++) {
        if (s_state.effects[i].active &&
            s_state.effects[i].identity.type == (uint8_t)type) {
            return true;
        }
    }
    return false;
}

static bool protection_evidence_equal(const cleanup_protection_evidence_t *a,
                                      const cleanup_protection_evidence_t *b)
{
    return a->evidence_id == b->evidence_id &&
           a->namespace_epoch == b->namespace_epoch &&
           a->operation_generation == b->operation_generation &&
           a->protection_id == b->protection_id &&
           a->required_scope == b->required_scope &&
           a->released_scope == b->released_scope &&
           a->state == b->state &&
           a->evidence_valid == b->evidence_valid &&
           a->evidence_version == b->evidence_version &&
           a->release_authorization_id == b->release_authorization_id &&
           a->release_commit_record_id == b->release_commit_record_id;
}

static bool not_required_evidence_equal(
    const cleanup_not_required_evidence_t *a,
    const cleanup_not_required_evidence_t *b)
{
    return a->evidence_id == b->evidence_id &&
           a->namespace_epoch == b->namespace_epoch &&
           a->operation_generation == b->operation_generation &&
           a->scope == b->scope &&
           a->obligation_set_version == b->obligation_set_version &&
           a->inventory_version == b->inventory_version &&
           a->evidence_version == b->evidence_version &&
           a->authority_id == b->authority_id &&
           a->evidence_valid == b->evidence_valid;
}

static cleanup_not_required_evidence_t *find_not_required_evidence(
    uint32_t evidence_id)
{
    uint8_t i;

    if (evidence_id == 0U) {
        return NULL;
    }
    for (i = 0; i < s_not_required_evidence_count; i++) {
        if (s_not_required_evidence[i].evidence_id == evidence_id) {
            return &s_not_required_evidence[i];
        }
    }
    return NULL;
}

static cleanup_protection_evidence_t *find_protection_evidence(
    uint32_t evidence_id)
{
    uint8_t i;

    if (evidence_id == 0U) {
        return NULL;
    }
    for (i = 0; i < s_protection_evidence_count; i++) {
        if (s_protection_evidence[i].evidence_id == evidence_id) {
            return &s_protection_evidence[i];
        }
    }
    return NULL;
}

static bool protection_allows_release(
    const cleanup_protection_evidence_t *protection)
{
    if (protection->evidence_id == 0U ||
        protection->namespace_epoch != s_state.namespace_epoch ||
        protection->operation_generation != s_state.operation_generation ||
        protection->protection_id == 0U ||
        protection->required_scope != s_state.scope ||
        !protection->evidence_valid ||
        protection->evidence_version == 0U) {
        return false;
    }
    if (protection->state == CLEANUP_PROTECTION_NONE) {
        return true;
    }
    if (protection->state == CLEANUP_PROTECTION_RELEASED) {
        return protection->released_scope == protection->required_scope &&
               protection->release_authorization_id != 0U &&
               protection->release_commit_record_id != 0U;
    }
    return false;
}

static bool not_required_evidence_valid(
    const cleanup_not_required_evidence_t *evidence)
{
    return evidence->evidence_id != 0U &&
           evidence->namespace_epoch == s_state.namespace_epoch &&
           evidence->operation_generation == s_state.operation_generation &&
           evidence->scope == s_state.scope &&
           evidence->obligation_set_version == s_state.obligation_set_version &&
           evidence->inventory_version == APP_CLEANUP_INVENTORY_VERSION &&
           evidence->evidence_version != 0U &&
           evidence->authority_id != 0U &&
           evidence->evidence_valid;
}

static bool next_evidence_id(uint32_t *out)
{
    if (s_next_evidence_id == UINT32_MAX) {
        return false;
    }
    s_next_evidence_id++;
    *out = s_next_evidence_id;
    return true;
}

bool cleanup_obligation_reset(uint32_t scope, uint32_t operation_generation,
                              uint32_t namespace_epoch, bool namespace_trusted)
{
    if (!namespace_trusted || namespace_epoch == 0U) {
        return false;
    }
    if (s_namespace_valid && namespace_epoch <= s_namespace_epoch) {
        return false;
    }
    if (s_namespace_valid) {
        memset(s_effect_generation, 0, sizeof(s_effect_generation));
        memset(s_effect_completed, 0, sizeof(s_effect_completed));
    }
    s_namespace_epoch = namespace_epoch;
    s_namespace_valid = true;
    s_build_identity_set = false;
    memset(s_build_identity, 0, sizeof(s_build_identity));

    memset(&s_state, 0, sizeof(s_state));
    s_state.scope = scope;
    s_state.operation_generation = operation_generation;
    s_state.namespace_epoch = namespace_epoch;
    s_state.protection.state = CLEANUP_PROTECTION_UNKNOWN;

    memset(s_not_required_evidence, 0, sizeof(s_not_required_evidence));
    s_not_required_evidence_count = 0;
    memset(s_protection_evidence, 0, sizeof(s_protection_evidence));
    s_protection_evidence_count = 0;
    return true;
}

bool cleanup_obligation_set_build_identity(const char *identity)
{
    size_t len;

    if (identity == NULL) {
        return false;
    }
    len = strlen(identity);
    if (len == 0U || len >= sizeof(s_build_identity)) {
        return false;
    }
    if (s_build_identity_set) {
        /* Build identity is immutable within a registry namespace. Returning
         * to an old string must not revive an old proof. */
        return strcmp(s_build_identity, identity) == 0;
    }
    memcpy(s_build_identity, identity, len + 1U);
    s_build_identity_set = true;
    return true;
}

bool cleanup_obligation_register_not_required_evidence(
    cleanup_not_required_evidence_t *evidence)
{
    uint32_t id;

    if (evidence == NULL ||
        s_not_required_evidence_count >= APP_CLEANUP_MAX_EVIDENCE ||
        evidence->namespace_epoch != s_state.namespace_epoch ||
        evidence->operation_generation != s_state.operation_generation ||
        evidence->scope != s_state.scope ||
        evidence->obligation_set_version != s_state.obligation_set_version ||
        evidence->inventory_version != APP_CLEANUP_INVENTORY_VERSION ||
        evidence->evidence_version == 0U ||
        evidence->authority_id == 0U ||
        !evidence->evidence_valid ||
        !next_evidence_id(&id)) {
        return false;
    }

    evidence->evidence_id = id;
    s_not_required_evidence[s_not_required_evidence_count] = *evidence;
    s_not_required_evidence_count++;
    return true;
}

bool cleanup_obligation_register_protection_evidence(
    cleanup_protection_evidence_t *evidence)
{
    uint32_t id;

    if (evidence == NULL ||
        s_protection_evidence_count >= APP_CLEANUP_MAX_EVIDENCE ||
        evidence->namespace_epoch != s_state.namespace_epoch ||
        evidence->operation_generation != s_state.operation_generation ||
        evidence->required_scope != s_state.scope ||
        evidence->protection_id == 0U ||
        evidence->evidence_version == 0U ||
        !evidence->evidence_valid ||
        !next_evidence_id(&id)) {
        return false;
    }

    evidence->evidence_id = id;
    s_protection_evidence[s_protection_evidence_count] = *evidence;
    s_protection_evidence_count++;
    return true;
}

bool cleanup_obligation_use_protection_evidence(uint32_t evidence_id)
{
    cleanup_protection_evidence_t *evidence =
        find_protection_evidence(evidence_id);

    if (evidence == NULL) {
        return false;
    }
    s_state.protection = *evidence;
    return true;
}

bool cleanup_obligation_commit_decision(uint32_t generation)
{
    if (generation == 0U || generation <= s_state.decision_generation) {
        return false;
    }
    s_state.decision_generation = generation;
    return true;
}

uint32_t cleanup_obligation_decision_generation(void)
{
    return s_state.decision_generation;
}

uint32_t cleanup_obligation_set_version(void)
{
    return s_state.obligation_set_version;
}

uint8_t cleanup_obligation_count(void)
{
    return s_state.obligation_count;
}

bool cleanup_obligation_register(cleanup_obligation_type_t type,
                                 uint32_t required_effect_mask,
                                 uint32_t *obligation_id_out)
{
    cleanup_obligation_record_t *record;
    uint32_t all_effects = (1U << CLEANUP_EFFECT_COUNT) - 1U;

    if ((unsigned)type >= CLEANUP_OBLIGATION_TYPE_COUNT ||
        required_effect_mask == 0U ||
        (required_effect_mask & ~all_effects) != 0U ||
        s_state.obligation_count >= APP_CLEANUP_MAX_OBLIGATIONS ||
        !version_has_headroom()) {
        return false;
    }

    record = &s_state.obligations[s_state.obligation_count];
    memset(record, 0, sizeof(*record));
    record->obligation_id = (uint32_t)s_state.obligation_count + 1U;
    record->type = (uint8_t)type;
    record->state = CLEANUP_OBL_OPEN;
    record->required_effect_mask = required_effect_mask;
    s_state.obligation_count++;
    s_state.obligation_set_version++;

    if (obligation_id_out != NULL) {
        *obligation_id_out = record->obligation_id;
    }
    return true;
}

bool cleanup_obligation_mark_handoff_pending(uint32_t obligation_id)
{
    cleanup_obligation_record_t *record = find_obligation(obligation_id);

    if (record == NULL || record->state != CLEANUP_OBL_OPEN ||
        !version_has_headroom()) {
        return false;
    }
    record->state = CLEANUP_OBL_HANDOFF_PENDING;
    s_state.obligation_set_version++;
    return true;
}

bool cleanup_obligation_mark_unknown(uint32_t obligation_id)
{
    cleanup_obligation_record_t *record = find_obligation(obligation_id);

    if (record == NULL || obligation_is_terminal(record->state) ||
        !version_has_headroom()) {
        return false;
    }
    record->state = CLEANUP_OBL_UNKNOWN;
    s_state.obligation_set_version++;
    return true;
}

bool cleanup_effect_identity_alloc(cleanup_effect_type_t type,
                                   cleanup_effect_identity_t *out)
{
    uint32_t next;

    if (out == NULL ||
        (unsigned)type >= CLEANUP_EFFECT_COUNT ||
        !s_namespace_valid ||
        s_effect_generation[type] == UINT32_MAX) {
        return false;
    }

    next = s_effect_generation[type] + 1U;
    s_effect_generation[type] = next;

    out->namespace_epoch = s_state.namespace_epoch;
    out->operation_generation = s_state.operation_generation;
    out->scope = s_state.scope;
    out->type = (uint8_t)type;
    out->generation = next;
    return true;
}

bool cleanup_effect_begin(const cleanup_effect_identity_t *identity,
                          uint32_t covered_obligation_mask)
{
    cleanup_effect_record_t *effect;
    uint32_t valid_obligations;
    uint8_t i;

    if (identity == NULL ||
        (unsigned)identity->type >= CLEANUP_EFFECT_COUNT ||
        identity->generation == 0U ||
        identity->namespace_epoch != s_state.namespace_epoch ||
        identity->operation_generation != s_state.operation_generation ||
        identity->scope != s_state.scope ||
        covered_obligation_mask == 0U ||
        s_state.effect_count >= APP_CLEANUP_MAX_EFFECTS ||
        !version_has_headroom()) {
        return false;
    }

    if (identity->generation > s_effect_generation[identity->type] ||
        identity->generation <= s_effect_completed[identity->type] ||
        find_effect(identity) != NULL) {
        return false;
    }

    if (effect_type_active((cleanup_effect_type_t)identity->type)) {
        return false;
    }

    valid_obligations = (1U << s_state.obligation_count) - 1U;
    if ((covered_obligation_mask & ~valid_obligations) != 0U) {
        return false;
    }

    for (i = 0; i < s_state.obligation_count; i++) {
        if ((covered_obligation_mask & (1U << i)) != 0U &&
            (obligation_is_terminal(s_state.obligations[i].state) ||
             s_state.obligations[i].inflight_effect_count != 0U)) {
            return false;
        }
    }

    effect = &s_state.effects[s_state.effect_count];
    memset(effect, 0, sizeof(*effect));
    effect->identity = *identity;
    effect->covered_obligation_mask = covered_obligation_mask;
    effect->result = CLEANUP_EFFECT_UNKNOWN;
    effect->active = true;
    s_state.effect_count++;

    for (i = 0; i < s_state.obligation_count; i++) {
        cleanup_obligation_record_t *record = &s_state.obligations[i];
        bool covered = (covered_obligation_mask & (1U << i)) != 0U;

        if (!covered) {
            continue;
        }
        record->inflight_effect_count++;
        if (record->state == CLEANUP_OBL_OPEN) {
            record->state = CLEANUP_OBL_CLAIMED;
            s_state.obligation_set_version++;
        } else if (record->state == CLEANUP_OBL_HANDOFF_PENDING ||
                   record->state == CLEANUP_OBL_CLAIMED) {
            record->state = CLEANUP_OBL_EXECUTING;
            s_state.obligation_set_version++;
        }
    }
    return true;
}

bool cleanup_effect_complete(const cleanup_effect_identity_t *identity,
                             cleanup_effect_result_t result,
                             bool evidence_valid)
{
    cleanup_effect_record_t *effect;
    uint32_t covered_mask;
    uint8_t i;

    if (identity == NULL || !version_has_headroom()) {
        return false;
    }
    effect = find_effect(identity);
    if (effect == NULL || !effect->active) {
        return false;
    }

    covered_mask = effect->covered_obligation_mask;
    effect->active = false;
    effect->result = result;
    effect->evidence_valid = evidence_valid;
    if (s_effect_completed[identity->type] < identity->generation) {
        s_effect_completed[identity->type] = identity->generation;
    }

    for (i = 0; i < s_state.obligation_count; i++) {
        cleanup_obligation_record_t *record = &s_state.obligations[i];

        if ((covered_mask & (1U << i)) == 0U) {
            continue;
        }
        if (record->inflight_effect_count > 0U) {
            record->inflight_effect_count--;
        }
        if (obligation_is_terminal(record->state)) {
            continue;
        }

        if (result == CLEANUP_EFFECT_OK && evidence_valid) {
            record->completed_effect_mask |= (1U << identity->type);
            if ((record->completed_effect_mask & record->required_effect_mask) ==
                    record->required_effect_mask &&
                record->inflight_effect_count == 0U) {
                record->state = CLEANUP_OBL_RESOLVED;
            } else {
                record->state = CLEANUP_OBL_EXECUTING;
            }
            s_state.obligation_set_version++;
        } else if (result == CLEANUP_EFFECT_FAIL) {
            record->state = evidence_valid ? CLEANUP_OBL_ABANDONED_WITH_EVIDENCE
                                           : CLEANUP_OBL_UNKNOWN;
            s_state.obligation_set_version++;
        } else {
            /* OK without evidence, explicit UNKNOWN, or an invalid enum value
             * all fail closed. */
            record->state = CLEANUP_OBL_UNKNOWN;
            s_state.obligation_set_version++;
        }
    }
    return true;
}

bool cleanup_release_proof_build(cleanup_release_proof_t *out)
{
    if (out == NULL || s_state.obligation_count == 0U ||
        !s_build_identity_set) {
        return false;
    }

    memset(out, 0, sizeof(*out));
    out->inventory_version = APP_CLEANUP_INVENTORY_VERSION;
    memcpy(out->build_identity, s_build_identity, sizeof(out->build_identity));
    out->scope = s_state.scope;
    out->operation_generation = s_state.operation_generation;
    out->namespace_epoch = s_state.namespace_epoch;
    out->obligation_set_version = s_state.obligation_set_version;
    out->decision_generation = s_state.decision_generation;
    out->protection = s_state.protection;
    out->not_required = 0U;
    out->obligation_count = s_state.obligation_count;
    memcpy(out->obligations, s_state.obligations, sizeof(out->obligations));
    out->effect_count = s_state.effect_count;
    memcpy(out->effects, s_state.effects, sizeof(out->effects));
    return true;
}

bool cleanup_not_required_proof_build(cleanup_release_proof_t *out,
                                      uint32_t evidence_id)
{
    cleanup_not_required_evidence_t *evidence =
        find_not_required_evidence(evidence_id);

    if (out == NULL ||
        evidence == NULL ||
        s_state.obligation_count != 0U ||
        s_state.effect_count != 0U ||
        !s_build_identity_set ||
        !protection_allows_release(&s_state.protection) ||
        !not_required_evidence_valid(evidence)) {
        return false;
    }

    memset(out, 0, sizeof(*out));
    out->inventory_version = APP_CLEANUP_INVENTORY_VERSION;
    memcpy(out->build_identity, s_build_identity, sizeof(out->build_identity));
    out->scope = s_state.scope;
    out->operation_generation = s_state.operation_generation;
    out->namespace_epoch = s_state.namespace_epoch;
    out->obligation_set_version = s_state.obligation_set_version;
    out->decision_generation = s_state.decision_generation;
    out->protection = s_state.protection;
    out->not_required = 1U;
    out->not_required_evidence = *evidence;
    out->obligation_count = 0U;
    out->effect_count = 0U;
    return true;
}

bool cleanup_release_proof_validate(const cleanup_release_proof_t *proof)
{
    uint8_t i;

    if (proof == NULL ||
        proof->inventory_version != APP_CLEANUP_INVENTORY_VERSION ||
        !s_build_identity_set ||
        s_build_identity[0] == '\0' ||
        strcmp(proof->build_identity, s_build_identity) != 0 ||
        proof->scope != s_state.scope ||
        proof->operation_generation != s_state.operation_generation ||
        proof->namespace_epoch != s_state.namespace_epoch ||
        proof->obligation_set_version != s_state.obligation_set_version ||
        proof->decision_generation != s_state.decision_generation ||
        !protection_evidence_equal(&proof->protection, &s_state.protection) ||
        !protection_allows_release(&s_state.protection)) {
        return false;
    }

    {
        cleanup_protection_evidence_t *stored =
            find_protection_evidence(proof->protection.evidence_id);
        if (stored == NULL ||
            !protection_evidence_equal(stored, &proof->protection)) {
            return false;
        }
    }

    for (i = 0; i < s_state.effect_count; i++) {
        if (s_state.effects[i].active) {
            return false;
        }
    }
    if (proof->effect_count != s_state.effect_count) {
        return false;
    }

    if (proof->not_required != 0U) {
        cleanup_not_required_evidence_t *stored =
            find_not_required_evidence(proof->not_required_evidence.evidence_id);

        return s_state.obligation_count == 0U &&
               proof->obligation_count == 0U &&
               proof->effect_count == 0U &&
               stored != NULL &&
               not_required_evidence_equal(stored,
                                           &proof->not_required_evidence) &&
               not_required_evidence_valid(stored);
    }

    if (s_state.obligation_count == 0U ||
        proof->obligation_count != s_state.obligation_count) {
        return false;
    }

    for (i = 0; i < s_state.obligation_count; i++) {
        const cleanup_obligation_record_t *p = &proof->obligations[i];
        const cleanup_obligation_record_t *r = &s_state.obligations[i];

        if (p->obligation_id != r->obligation_id ||
            p->type != r->type ||
            p->state != r->state ||
            p->state != CLEANUP_OBL_RESOLVED ||
            p->required_effect_mask != r->required_effect_mask ||
            p->completed_effect_mask != r->completed_effect_mask ||
            p->inflight_effect_count != 0U ||
            (p->completed_effect_mask & p->required_effect_mask) !=
                p->required_effect_mask) {
            return false;
        }
    }

    for (i = 0; i < s_state.effect_count; i++) {
        const cleanup_effect_record_t *p = &proof->effects[i];
        const cleanup_effect_record_t *r = &s_state.effects[i];

        if (!effect_identity_equal(&p->identity, &r->identity) ||
            p->covered_obligation_mask != r->covered_obligation_mask ||
            p->result != r->result ||
            p->evidence_valid != r->evidence_valid ||
            p->active != r->active ||
            p->active) {
            return false;
        }
    }
    return true;
}

#ifdef CLEANUP_OBLIGATION_TEST
void cleanup_obligation_test_set_effect_generation(cleanup_effect_type_t type,
                                                   uint32_t value)
{
    if ((unsigned)type < CLEANUP_EFFECT_COUNT) {
        s_effect_generation[type] = value;
    }
}

void cleanup_obligation_test_set_set_version(uint32_t value)
{
    s_state.obligation_set_version = value;
}
#endif
