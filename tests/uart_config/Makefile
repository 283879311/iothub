# Linux, Python 3, C11, pthread and managed cJSON (after idf.py reconfigure).
CC ?= cc
BUILD ?= build
CJSON_DIR ?= ../../managed_components/espressif__cjson/cJSON
MAIN = ../../main
CPPFLAGS += -Istub -I../data_pipe/stub -include ../data_pipe/stub/sdkconfig.h \
            -I$(MAIN) -I../netcheck/lifecycle/stub -I../operation_host/stub -I$(CJSON_DIR) -I$(BUILD)
CFLAGS += -std=c11 -O2 -g -Wall -Wextra -Werror -pthread -ffunction-sections -fdata-sections $(EXTRA_FLAGS)
SRC = test_uart_config.c $(CJSON_DIR)/cJSON.c $(addprefix $(MAIN)/,config_apply.c cfg_ipv4.c \
      cmd_cfg_txn.c cmd_context.c cmd_policy.c cmd_v1.c cmd_v1_id.c cmd_v1_id_json.c \
      cmd_error.c cmd_uart.c uart.c)
.PHONY: run
run: $(BUILD)/test_uart_config
	timeout 30 $<

$(BUILD)/paths.inc: paths.py $(MAIN)/config.c $(MAIN)/cmd.c $(MAIN)/mqtt.c $(MAIN)/ota.c $(MAIN)/ble_cmd.c
	mkdir -p $(BUILD)
	python3 paths.py > $@

$(BUILD)/test_uart_config: $(SRC) host_fixture.h cas_nvs.h test_cas.h $(BUILD)/paths.inc Makefile $(wildcard stub/*.h stub/*/*.h $(MAIN)/*.h)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(SRC) -Wl,--gc-sections -lm -o $@
