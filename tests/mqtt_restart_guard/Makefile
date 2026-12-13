CC ?= cc
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror
BIN := mqtt_restart_guard_test
BIN_POKE := poke_cancel_guard_test
SRCS := test_mqtt_restart_guard.c
SRCS_POKE := test_poke_cancel_guard.c

.PHONY: all run clean
all: $(BIN) $(BIN_POKE)

$(BIN): $(SRCS)
	$(CC) $(CFLAGS) -pthread -o $@ $(SRCS)

$(BIN_POKE): $(SRCS_POKE)
	$(CC) $(CFLAGS) -pthread -o $@ $(SRCS_POKE)

run: $(BIN) $(BIN_POKE)
	./$(BIN)
	./$(BIN_POKE)
	python3 test_source_guard.py

clean:
	rm -f $(BIN) $(BIN_POKE)
