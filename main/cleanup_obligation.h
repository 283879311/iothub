#pragma once

#include <stdbool.h>
#include <stdint.h>

/* Cleanup obligation registry / release proof model (D6-D10).
 *
 * Pure logic: no ESP-IDF, no FreeRTOS, no heap.
 *
 * Trust/authority boundary:
 *   - NOT_REQUIRED and Protection evidence must be registered through the
 *     authority APIs below and are referenced by evidence_id.
 *   - Only the production authority/integration layer may call the evidence
 *     registration APIs; the module validates the stored registry record, not
 *     an ad-hoc caller-provided boolean.
 *
 * Synchronization contract: all APIs must be called from one serialized
 * context. proof build/validate must not race with reset/register/effect
 * begin/complete. Production integration must provide that serialization. */

#define APP_CLEANUP_MAX_OBLIGATIONS 8
#define APP_CLEANUP_MAX_EFFECTS 8
#define APP_CLEANUP_MAX_EVIDENCE 8
#define APP_CLEANUP_BUILD_IDENTITY_LEN 65
#define APP_CLEANUP_INVENTORY_VERSION 1

typedef enum {
    CLEANUP_EFFECT_RESTART = 0,
    CLEANUP_EFFECT_NETCHECK_CANCEL,
    CLEANUP_EFFECT_TRX_CANCEL,
    CLEANUP_EFFECT_SCAN_STOP,
    CLEANUP_EFFECT_COUNT,
} cleanup_effect_type_t;

typedef enum {
    CLEANUP_EFFECT_OK = 0,
    CLEANUP_EFFECT_FAIL,
    CLEANUP_EFFECT_UNKNOWN,
} cleanup_effect_result_t;

typedef struct {
    uint32_t namespace_epoch;
    uint32_t operation_generation;
    uint32_t scope;
    uint32_t generation;
    uint8_t type;
} cleanup_effect_identity_t;

typedef enum {
    CLEANUP_OBLIGATION_GENERIC = 0,
    CLEANUP_OBLIGATION_TRIAL_JOB,
    CLEANUP_OBLIGATION_STA_RESTORE,
    CLEANUP_OBLIGATION_EFFECT_RESULT,
    CLEANUP_OBLIGATION_TYPE_COUNT,
} cleanup_obligation_type_t;

typedef enum {
    CLEANUP_OBL_OPEN = 0,
    CLEANUP_OBL_CLAIMED,
    CLEANUP_OBL_EXECUTING,
    CLEANUP_OBL_HANDOFF_PENDING,
    CLEANUP_OBL_UNKNOWN,
    CLEANUP_OBL_RESOLVED,
    CLEANUP_OBL_ABANDONED_WITH_EVIDENCE,
} cleanup_obligation_state_t;

typedef enum {
    CLEANUP_PROTECTION_NONE = 0,
    CLEANUP_PROTECTION_REQUIRED,
    CLEANUP_PROTECTION_RELEASED,
    CLEANUP_PROTECTION_UNKNOWN,
} cleanup_protection_state_t;

typedef struct {
    uint32_t evidence_id;
    uint32_t namespace_epoch;
    uint32_t operation_generation;
    uint32_t protection_id;
    uint32_t required_scope;
    uint32_t released_scope;
    cleanup_protection_state_t state;
    bool evidence_valid;
    uint32_t evidence_version;
    uint32_t release_authorization_id;
    uint32_t release_commit_record_id;
} cleanup_protection_evidence_t;

typedef struct {
    uint32_t evidence_id;
    uint32_t namespace_epoch;
    uint32_t operation_generation;
    uint32_t scope;
    uint32_t obligation_set_version;
    uint32_t inventory_version;
    uint32_t evidence_version;
    uint32_t authority_id;
    bool evidence_valid;
} cleanup_not_required_evidence_t;

typedef struct {
    cleanup_effect_identity_t identity;
    uint32_t covered_obligation_mask;
    cleanup_effect_result_t result;
    bool evidence_valid;
    bool active;
} cleanup_effect_record_t;

typedef struct {
    uint32_t obligation_id;
    uint8_t type;
    cleanup_obligation_state_t state;
    uint32_t required_effect_mask;
    uint32_t completed_effect_mask;
    uint8_t inflight_effect_count;
} cleanup_obligation_record_t;

typedef struct {
    uint32_t inventory_version;
    char build_identity[APP_CLEANUP_BUILD_IDENTITY_LEN];
    uint32_t scope;
    uint32_t operation_generation;
    uint32_t namespace_epoch;
    uint32_t obligation_set_version;
    uint32_t decision_generation;
    cleanup_protection_evidence_t protection;
    uint8_t not_required;
    cleanup_not_required_evidence_t not_required_evidence;
    uint8_t obligation_count;
    cleanup_obligation_record_t obligations[APP_CLEANUP_MAX_OBLIGATIONS];
    uint8_t effect_count;
    cleanup_effect_record_t effects[APP_CLEANUP_MAX_EFFECTS];
} cleanup_release_proof_t;

/* namespace_trusted must reflect a trusted persistent boot/instance epoch.
 * Untrusted namespace input is rejected; the module cannot prove continuity
 * across MCU reset by itself. */
bool cleanup_obligation_reset(uint32_t scope, uint32_t operation_generation,
                              uint32_t namespace_epoch, bool namespace_trusted);
bool cleanup_obligation_set_build_identity(const char *identity);

bool cleanup_obligation_register_not_required_evidence(
    cleanup_not_required_evidence_t *evidence);
bool cleanup_obligation_register_protection_evidence(
    cleanup_protection_evidence_t *evidence);
bool cleanup_obligation_use_protection_evidence(uint32_t evidence_id);

bool cleanup_obligation_commit_decision(uint32_t generation);
uint32_t cleanup_obligation_decision_generation(void);

uint32_t cleanup_obligation_set_version(void);
uint8_t cleanup_obligation_count(void);

bool cleanup_obligation_register(cleanup_obligation_type_t type,
                                 uint32_t required_effect_mask,
                                 uint32_t *obligation_id_out);
bool cleanup_obligation_mark_handoff_pending(uint32_t obligation_id);
bool cleanup_obligation_mark_unknown(uint32_t obligation_id);

bool cleanup_effect_identity_alloc(cleanup_effect_type_t type,
                                   cleanup_effect_identity_t *out);
bool cleanup_effect_begin(const cleanup_effect_identity_t *identity,
                          uint32_t covered_obligation_mask);
bool cleanup_effect_complete(const cleanup_effect_identity_t *identity,
                             cleanup_effect_result_t result,
                             bool evidence_valid);

bool cleanup_release_proof_build(cleanup_release_proof_t *out);
bool cleanup_not_required_proof_build(cleanup_release_proof_t *out,
                                      uint32_t evidence_id);
bool cleanup_release_proof_validate(const cleanup_release_proof_t *proof);

#ifdef CLEANUP_OBLIGATION_TEST
void cleanup_obligation_test_set_effect_generation(cleanup_effect_type_t type,
                                                   uint32_t value);
void cleanup_obligation_test_set_set_version(uint32_t value);
#endif
