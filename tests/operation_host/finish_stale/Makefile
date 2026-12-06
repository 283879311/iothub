CC ?= cc
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror -pthread
CPPFLAGS ?= -I.. -I../stub -I../../../main
BUILD := build
BIN := $(BUILD)/test_finish_stale
OLD_BIN := $(BUILD)/test_finish_stale_old
COMMON_SRCS := test_operation_finish_stale.c ../rtos_shim.c ../../../main/operation_state.c
HDRS := ../rtos_shim.h ../../../main/operation.h ../../../main/operation_state.h \
        ../stub/esp_err.h ../stub/esp_log.h ../stub/esp_random.h ../stub/esp_timer.h \
        ../stub/esp_system.h ../stub/esp_heap_caps.h ../stub/sdkconfig.h \
        ../stub/freertos/FreeRTOS.h ../stub/freertos/task.h \
        ../stub/freertos/event_groups.h ../stub/freertos/semphr.h \
        ../stub/driver/gpio.h ../stub/driver/uart.h

.PHONY: all run old clean
all: $(BIN) $(OLD_BIN)

$(BUILD):
	mkdir -p $(BUILD)

$(BIN): $(COMMON_SRCS) ../../../main/operation.c $(HDRS) | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $@ $(COMMON_SRCS) ../../../main/operation.c

$(BUILD)/operation_old.c: | $(BUILD)
	git -C ../../.. show 49e3f33:main/operation.c > $@

$(OLD_BIN): $(COMMON_SRCS) $(BUILD)/operation_old.c $(HDRS)
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $@ $(COMMON_SRCS) $(BUILD)/operation_old.c

run: $(BIN)
	./$(BIN)

old: $(OLD_BIN)
	@./$(OLD_BIN); rc=$$?; \
	  if [ $$rc -eq 0 ]; then echo "OLD_UNEXPECTED_PASS"; exit 1; fi; \
	  echo "OLD_IMPL_FAIL_AS_EXPECTED rc=$$rc"

clean:
	rm -rf $(BUILD)
