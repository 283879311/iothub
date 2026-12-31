CC ?= cc
MAIN = ../../main
BUILD ?= build
CJSON_DIR ?= ../../managed_components/espressif__cjson/cJSON
FIX = ../uart_config
CPPFLAGS += -Istub -I$(FIX) -I$(FIX)/stub -I../data_pipe/stub -include ../data_pipe/stub/sdkconfig.h \
            -I$(MAIN) -I../netcheck/lifecycle/stub -I../operation_host/stub -I$(CJSON_DIR) -I$(BUILD)
CFLAGS += -std=c11 -O2 -g -Wall -Wextra -Werror -pthread -ffunction-sections -fdata-sections $(EXTRA_FLAGS)
SRC = test_gateway.c $(CJSON_DIR)/cJSON.c $(addprefix $(MAIN)/,config_apply.c config_cloud.c cfg_ipv4.c \
      cmd_cfg_txn.c cmd_context.c cmd_policy.c cmd_v1.c cmd_v1_id.c cmd_v1_id_json.c \
      cmd_error.c cmd_uart.c uart.c cmd_data_routes.c transport_ble.c mqtt_rx.c mqtt_event.c ota_tb.c ota_download.c ota_store.c ota_transaction.c data_pipe.c)
.DELETE_ON_ERROR:
.PHONY: run
run: $(BUILD)/test_gateway
	timeout 40 $<

$(BUILD)/paths.inc: $(FIX)/paths.py $(MAIN)/cmd.c $(MAIN)/mqtt.c $(MAIN)/ota.c $(MAIN)/ble_cmd.c
	mkdir -p $(BUILD)
	python3 $< > $@

$(BUILD)/transport.inc: paths.py $(MAIN)/mqtt.c $(MAIN)/bt_gatts_nimble.c
	mkdir -p $(BUILD)
	python3 $< > $@

$(BUILD)/test_gateway: $(SRC) $(BUILD)/paths.inc $(BUILD)/transport.inc Makefile \
    $(wildcard *.h stub/*.h stub/psa/*.h $(FIX)/*.h $(FIX)/stub/*.h $(FIX)/stub/*/*.h $(MAIN)/*.h)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(SRC) -Wl,--gc-sections -lcrypto -lm -o $@
