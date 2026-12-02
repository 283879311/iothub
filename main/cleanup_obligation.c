#include "cleanup_obligation.h"

#include <string.h>

typedef struct {
    bool used;
    cleanup_effect_identity_t identity;
    uint32_t covered_obligation_mask;
} cleanup_effect_record_t;

static struct {
    uint32_t scope;
    uint32_t operation_generation;
    uint32_t obligation_set_version;
    uint32_t decision_generation;
    cleanup_protection_state_t protection_state;
    uint8_t obligation_count;
    cleanup_obligation_record_t obligations[APP_CLEANUP_MAX_OBLIGATIONS];
    uint8_t effect_count;
    cleanup_effect_record_t effects[APP_CLEANUP_MAX_EFFECTS];
} s_state;

/* Effect generations are intentionally not reset with the registry: an effect
 * identity is never reused across operations. */
static uint32_t s_effect_generation[CLEANUP_EFFECT_COUNT];
static char s_build_identity[APP_CLEANUP_BUILD_IDENTITY_LEN];

static bool obligation_is_terminal(cleanup_obligation_state_t state)
{
    return state == CLEANUP_OBL_RESOLVED ||
           state == CLEANUP_OBL_UNKNOWN ||
           state == CLEANUP_OBL_ABANDONED_WITH_EVIDENCE;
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
    return a->type == b->type && a->scope == b->scope &&
           a->generation == b->generation;
}

static cleanup_effect_record_t *find_effect(const cleanup_effect_identity_t *identity)
{
    uint8_t i;

    for (i = 0; i < APP_CLEANUP_MAX_EFFECTS; i++) {
        if (s_state.effects[i].used &&
            effect_identity_equal(&s_state.effects[i].identity, identity)) {
            return &s_state.effects[i];
        }
    }
    return NULL;
}

void cleanup_obligation_reset(uint32_t scope, uint32_t operation_generation)
{
    memset(&s_state, 0, sizeof(s_state));
    s_state.scope = scope;
    s_state.operation_generation = operation_generation;
    s_state.protection_state = CLEANUP_PROTECTION_NONE;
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
    memcpy(s_build_identity, identity, len + 1U);
    return true;
}

void cleanup_obligation_set_protection_state(cleanup_protection_state_t state)
{
    s_state.protection_state = state;
}

void cleanup_obligation_set_decision_generation(uint32_t generation)
{
    s_state.decision_generation = generation;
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
        s_state.obligation_count >= APP_CLEANUP_MAX_OBLIGATIONS) {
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

    if (record == NULL || record->state != CLEANUP_OBL_OPEN) {
        return false;
    }
    record->state = CLEANUP_OBL_HANDOFF_PENDING;
    s_state.obligation_set_version++;
    return true;
}

bool cleanup_obligation_mark_unknown(uint32_t obligation_id)
{
    cleanup_obligation_record_t *record = find_obligation(obligation_id);

    if (record == NULL || obligation_is_terminal(record->state)) {
        return false;
    }
    record->state = CLEANUP_OBL_UNKNOWN;
    s_state.obligation_set_version++;
    return true;
}

bool cleanup_effect_identity_alloc(cleanup_effect_type_t type, uint32_t scope,
                                   cleanup_effect_identity_t *out)
{
    uint32_t next;

    if (out == NULL || (unsigned)type >= CLEANUP_EFFECT_COUNT) {
        return false;
    }

    next = s_effect_generation[type] + 1U;
    if (next == 0U) {
        next = 1U;   /* 32-bit wrap: keep zero reserved as invalid. */
    }
    s_effect_generation[type] = next;

    out->type = (uint8_t)type;
    out->scope = scope;
    out->generation = next;
    return true;
}

bool cleanup_effect_begin(const cleanup_effect_identity_t *identity,
                          uint32_t covered_obligation_mask)
{
    cleanup_effect_record_t *effect = NULL;
    uint32_t valid_obligations;
    uint8_t i;

    if (identity == NULL ||
        (unsigned)identity->type >= CLEANUP_EFFECT_COUNT ||
        identity->generation == 0U ||
        covered_obligation_mask == 0U ||
        s_state.effect_count >= APP_CLEANUP_MAX_EFFECTS) {
        return false;
    }

    valid_obligations = (1U << s_state.obligation_count) - 1U;
    if ((covered_obligation_mask & ~valid_obligations) != 0U) {
        return false;
    }

    for (i = 0; i < APP_CLEANUP_MAX_EFFECTS; i++) {
        if (s_state.effects[i].used &&
            effect_identity_equal(&s_state.effects[i].identity, identity)) {
            return false;
        }
    }

    /* Pre-validate all covered obligations before changing any state. */
    for (i = 0; i < s_state.obligation_count; i++) {
        if ((covered_obligation_mask & (1U << i)) != 0U &&
            obligation_is_terminal(s_state.obligations[i].state)) {
            return false;
        }
    }

    for (i = 0; i < APP_CLEANUP_MAX_EFFECTS; i++) {
        if (!s_state.effects[i].used) {
            effect = &s_state.effects[i];
            break;
        }
    }
    if (effect == NULL) {
        return false;
    }

    effect->used = true;
    effect->identity = *identity;
    effect->covered_obligation_mask = covered_obligation_mask;
    s_state.effect_count++;

    for (i = 0; i < s_state.obligation_count; i++) {
        cleanup_obligation_record_t *record = &s_state.obligations[i];
        bool covered = (covered_obligation_mask & (1U << i)) != 0U;

        if (!covered) {
            continue;
        }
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

    if (identity == NULL) {
        return false;
    }
    effect = find_effect(identity);
    if (effect == NULL) {
        return false;
    }

    covered_mask = effect->covered_obligation_mask;
    effect->used = false;
    s_state.effect_count--;

    for (i = 0; i < s_state.obligation_count; i++) {
        cleanup_obligation_record_t *record = &s_state.obligations[i];

        if ((covered_mask & (1U << i)) == 0U ||
            obligation_is_terminal(record->state)) {
            continue;
        }

        if (result == CLEANUP_EFFECT_OK) {
            record->completed_effect_mask |= (1U << identity->type);
            if ((record->completed_effect_mask & record->required_effect_mask) ==
                record->required_effect_mask) {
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
            record->state = CLEANUP_OBL_UNKNOWN;
            s_state.obligation_set_version++;
        }
    }
    return true;
}

bool cleanup_release_proof_build(cleanup_release_proof_t *out)
{
    if (out == NULL || s_state.obligation_count == 0U) {
        return false;
    }

    memset(out, 0, sizeof(*out));
    out->inventory_version = APP_CLEANUP_INVENTORY_VERSION;
    memcpy(out->build_identity, s_build_identity, sizeof(out->build_identity));
    out->scope = s_state.scope;
    out->operation_generation = s_state.operation_generation;
    out->obligation_set_version = s_state.obligation_set_version;
    out->decision_generation = s_state.decision_generation;
    out->protection_state = (uint8_t)s_state.protection_state;
    out->not_required = 0U;
    out->obligation_count = s_state.obligation_count;
    memcpy(out->obligations, s_state.obligations, sizeof(out->obligations));
    return true;
}

bool cleanup_not_required_proof_build(cleanup_release_proof_t *out)
{
    if (out == NULL || s_state.obligation_count != 0U ||
        s_state.effect_count != 0U) {
        return false;
    }

    memset(out, 0, sizeof(*out));
    out->inventory_version = APP_CLEANUP_INVENTORY_VERSION;
    memcpy(out->build_identity, s_build_identity, sizeof(out->build_identity));
    out->scope = s_state.scope;
    out->operation_generation = s_state.operation_generation;
    out->obligation_set_version = s_state.obligation_set_version;
    out->decision_generation = s_state.decision_generation;
    out->protection_state = (uint8_t)s_state.protection_state;
    out->not_required = 1U;
    out->obligation_count = 0U;
    return true;
}

bool cleanup_release_proof_validate(const cleanup_release_proof_t *proof)
{
    uint8_t i;

    if (proof == NULL ||
        proof->inventory_version != APP_CLEANUP_INVENTORY_VERSION ||
        s_build_identity[0] == '\0' ||
        strcmp(proof->build_identity, s_build_identity) != 0 ||
        proof->scope != s_state.scope ||
        proof->operation_generation != s_state.operation_generation ||
        proof->obligation_set_version != s_state.obligation_set_version ||
        proof->decision_generation != s_state.decision_generation ||
        (s_state.protection_state != CLEANUP_PROTECTION_NONE &&
         s_state.protection_state != CLEANUP_PROTECTION_RELEASED) ||
        proof->protection_state != (uint8_t)s_state.protection_state ||
        s_state.effect_count != 0U) {
        return false;
    }

    if (proof->not_required != 0U) {
        return s_state.obligation_count == 0U && proof->obligation_count == 0U;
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
            p->required_effect_mask != r->required_effect_mask ||
            p->completed_effect_mask != r->completed_effect_mask ||
            p->state != CLEANUP_OBL_RESOLVED ||
            (p->completed_effect_mask & p->required_effect_mask) !=
                p->required_effect_mask) {
            return false;
        }
    }
    return true;
}
