#pragma once

#include <stdbool.h>
#include <stdint.h>

/* Minimal cleanup obligation registry / release proof model (D6-D10).
 * Pure logic: no ESP-IDF, no FreeRTOS, no heap. */

#define APP_CLEANUP_MAX_OBLIGATIONS 8
#define APP_CLEANUP_MAX_EFFECTS 8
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
    uint8_t type;
    uint32_t scope;
    uint32_t generation;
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
    uint32_t obligation_id;
    uint8_t type;
    cleanup_obligation_state_t state;
    uint32_t required_effect_mask;
    uint32_t completed_effect_mask;
} cleanup_obligation_record_t;

typedef struct {
    uint32_t inventory_version;
    char build_identity[APP_CLEANUP_BUILD_IDENTITY_LEN];
    uint32_t scope;
    uint32_t operation_generation;
    uint32_t obligation_set_version;
    uint32_t decision_generation;
    uint8_t protection_state;
    uint8_t not_required;
    uint8_t obligation_count;
    cleanup_obligation_record_t obligations[APP_CLEANUP_MAX_OBLIGATIONS];
} cleanup_release_proof_t;

void cleanup_obligation_reset(uint32_t scope, uint32_t operation_generation);
bool cleanup_obligation_set_build_identity(const char *identity);
void cleanup_obligation_set_protection_state(cleanup_protection_state_t state);
void cleanup_obligation_set_decision_generation(uint32_t generation);

uint32_t cleanup_obligation_set_version(void);
uint8_t cleanup_obligation_count(void);

bool cleanup_obligation_register(cleanup_obligation_type_t type,
                                 uint32_t required_effect_mask,
                                 uint32_t *obligation_id_out);
bool cleanup_obligation_mark_handoff_pending(uint32_t obligation_id);
bool cleanup_obligation_mark_unknown(uint32_t obligation_id);

bool cleanup_effect_identity_alloc(cleanup_effect_type_t type, uint32_t scope,
                                   cleanup_effect_identity_t *out);
bool cleanup_effect_begin(const cleanup_effect_identity_t *identity,
                          uint32_t covered_obligation_mask);
bool cleanup_effect_complete(const cleanup_effect_identity_t *identity,
                             cleanup_effect_result_t result,
                             bool evidence_valid);

bool cleanup_release_proof_build(cleanup_release_proof_t *out);
bool cleanup_not_required_proof_build(cleanup_release_proof_t *out);
bool cleanup_release_proof_validate(const cleanup_release_proof_t *proof);
