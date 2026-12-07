CC ?= cc
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror -pthread
CPPFLAGS ?= -I.. -I../stub -I../../../main
BUILD := build
BIN := $(BUILD)/test_defer_busy

.PHONY: all run clean
all: $(BIN)

$(BUILD):
	mkdir -p $@

$(BIN): test_defer_busy.c ../rtos_shim.c ../../../main/operation.c \
        ../../../main/operation_state.c | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $@ $^

run: $(BIN)
	./$(BIN)

clean:
	rm -rf $(BUILD)
