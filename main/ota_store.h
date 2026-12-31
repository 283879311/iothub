#pragma once

#include "ota_tb.h"

/* Serialized OTA writer. NULL means success. No SDK handles escape. */
const char *ota_store_write(const app_ota_tb_target_t *target, uint32_t offset,
                            const void *data, size_t len);
const char *ota_store_seal(const app_ota_tb_target_t *target);
const char *ota_store_select(const app_ota_tb_target_t *target);
void ota_store_cancel(void);
