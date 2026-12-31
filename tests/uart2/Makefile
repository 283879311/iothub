CC ?= cc
MAIN = ../../main
BUILD ?= build
PEER = ../../examples/stc89c52rc
CJSON_DIR ?= ../../managed_components/espressif__cjson/cJSON
CPPFLAGS += -Istub -I../uart_config/stub -I../data_pipe/stub -I../operation_host/stub \
            -I$(MAIN) -I$(CJSON_DIR) -I$(PEER) -I$(BUILD) -DCONFIG_UART_ISR_IN_IRAM=1 \
            -DCONFIG_RELAY_GPIO=16 -DCONFIG_LED_GPIO=4 -DCONFIG_INPUT_GPIO=27
CFLAGS += -std=c11 -Wall -Wextra -Werror -g -O2 -pthread -ffunction-sections -fdata-sections $(EXTRA_FLAGS)
SRC = test_uart2.c $(PEER)/mcu01_peer.c $(CJSON_DIR)/cJSON.c \
      $(addprefix $(MAIN)/,cmd_uart2.c cmd_v1.c cmd_error.c cmd_context.c cmd_policy.c)
.PHONY: run
run: $(BUILD)/test_uart2
	timeout 10 $<
	python3 contract.py

$(BUILD)/branch.inc: $(MAIN)/cmd.c branch.py
	mkdir -p $(BUILD)
	python3 branch.py > $@

$(BUILD)/test_uart2: $(SRC) $(BUILD)/branch.inc Makefile stub/driver/uart.h $(PEER)/mcu01_peer.h $(wildcard $(MAIN)/*.h)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(SRC) -Wl,--gc-sections -o $@
