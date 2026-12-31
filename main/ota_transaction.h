#pragma once
#include "ota_download.h"

#if APP_TB_OTA_INSTALL
#include "esp_ota_ops.h"

/* Boot before starting networking. Only trial state crosses into the
 * confirmation task. All NVS operations run outside the MQTT runtime lock. */
void ota_tx_boot(void);
void ota_tx_services_ready(bool ok);
bool ota_tx_idle(void);
bool ota_tx_trial(void);
typedef enum { OTA_TX_WAIT, OTA_TX_VALID, OTA_TX_ROLLBACK_RETURNED } ota_tx_result_t;
ota_tx_result_t ota_tx_poll(uint32_t elapsed_ms);
esp_err_t ota_tx_rollback(void);
const char *ota_tx_select(const esp_partition_t *slot, const app_ota_tb_target_t *target,
                          const esp_app_desc_t *desc);

/* Call with M held. Return true to inhibit a download. */
bool ota_tx_observe(app_ota_tb_result_t result, const app_ota_tb_target_t *target);
void ota_tx_invalidate_snapshot(void);

/* Serialized MQTT callback only, outside M. */
void ota_tx_cleanup(void);
bool ota_tx_requery(uint32_t now);
const char *ota_tx_report(uint32_t now);
void ota_tx_queued(int mid, uint32_t now);
void ota_tx_published(int mid);
#endif
