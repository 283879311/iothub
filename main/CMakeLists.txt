option(APP_TB_OTA_INSTALL "Enable ThingsBoard OTA slot writes and boot selection" OFF)
option(APP_OPERATION_SELFTEST "Build G3 operation table/worker selftest (default OFF)" OFF)
option(APP_OPERATION_LIFECYCLE_TEST "Build G3 worker lifecycle/memory measurement (default OFF)" OFF)
option(APP_OPERATION_WORKER_STATIC "Use static FreeRTOS stack/TCB for the G3 worker (default OFF)" OFF)
option(APP_C1_TEST_HOOKS "Experiment-only C1 review hooks (cleanup pause + state-machine probe, default OFF)" OFF)
option(APP_C15_HOOK_TARGET "C15-2 test-only targeted expire hook and terminal invalidation (requires APP_C1_TEST_HOOKS; default OFF)" OFF)
option(APP_WIFI_FAULT_INJECT "Fault-injection hooks (apply/stop fail, connect hold, restart wake fail; default OFF)" OFF)
option(APP_CMD_MQTT_NET_TXN_TEST_BUILD "Enable MQTT network-transaction test build (default OFF)" OFF)
option(APP_C15_BUSY_DIAG "Build C15-2 BUSY-source diagnostic (test-only, default OFF)" OFF)
set(APP_C15_BUSY_DIAG_TAG "" CACHE STRING "Build tag for C15-2 BUSY diagnostic (required when ON)")

if(APP_C15_HOOK_TARGET AND NOT APP_C1_TEST_HOOKS)
    message(FATAL_ERROR "APP_C15_HOOK_TARGET=ON requires APP_C1_TEST_HOOKS=ON")
endif()
if(APP_C15_BUSY_DIAG)
    if(NOT APP_C15_BUSY_DIAG_TAG MATCHES "^C15-BUSY-DIAG-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9]$")
        message(FATAL_ERROR "APP_C15_BUSY_DIAG=ON requires APP_C15_BUSY_DIAG_TAG=C15-BUSY-DIAG-YYYYMMDD-NN")
    endif()
endif()

# cleanup_obligation.c is a host-test model; exclude it from firmware until a
# production cleanup integration and ownership/serialization design exists.
idf_component_register(
    SRCS "main.c" "auth.c" "auth_token.c" "ble_cmd.c" "bootstrap.c" "bt.c" "bt_gatts_nimble.c" "cmd.c" "cmd_context.c" "cmd_data_routes.c" "cmd_uart.c" "cmd_uart2.c" "cmd_gpio.c" "cmd_policy.c" "cmd_cfg_txn.c" "cmd_v1.c" "cmd_v1_id.c" "cmd_v1_id_json.c" "cmd_net_job.c" "cmd_error.c" "common.c" "config.c" "config_cloud.c" "config_apply.c" "cfg_ipv4.c" "data_pipe.c" "diag.c" "identity.c" "ip_conflict.c" "mem_guard.c" "mqtt.c" "mqtt_event.c" "mqtt_rx.c" "netcheck.c" "netcheck_policy.c" "operation.c" "operation_state.c" "ota.c" "ota_tb.c" "ota_download.c" "ota_store.c" "ota_transaction.c" "prov_pin.c" "sta_dns_plan.c" "state.c" "transport_ble.c" "uart.c" "wifi.c" "wifi_op_owner.c"
    INCLUDE_DIRS "."
    REQUIRES
        app_update
        bootloader_support
        bt
        esp_driver_gpio
        esp_driver_touch_sens
        esp_driver_uart
        esp_event
        esp_netif
        esp_partition
        esp_system
        esp_wifi
        lwip
        mbedtls
        mqtt
        cjson
        nvs_flash
        spi_flash
)
if(APP_TB_OTA_INSTALL)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE APP_TB_OTA_INSTALL=1)
endif()
if(APP_OPERATION_SELFTEST)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE APP_OPERATION_SELFTEST=1)
endif()
if(APP_C1_TEST_HOOKS)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE APP_C1_TEST_HOOKS=1)
endif()
if(APP_C15_HOOK_TARGET)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE APP_C15_HOOK_TARGET=1)
endif()
if(APP_WIFI_FAULT_INJECT)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE APP_WIFI_FAULT_INJECT=1)
endif()
if(APP_OPERATION_LIFECYCLE_TEST)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE APP_OPERATION_LIFECYCLE_TEST=1)
endif()
if(APP_OPERATION_WORKER_STATIC)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE APP_OPERATION_WORKER_STATIC=1)
endif()
if(APP_CMD_MQTT_NET_TXN_TEST_BUILD)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE
        APP_CMD_MQTT_NET_TXN_ENABLE=1
        APP_CMD_MQTT_NET_TXN_TEST_BUILD=1)
endif()
if(APP_C15_BUSY_DIAG)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE
        APP_C15_BUSY_DIAG=1
        APP_C15_BUSY_DIAG_TAG="${APP_C15_BUSY_DIAG_TAG}")
endif()

