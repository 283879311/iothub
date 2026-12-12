CC ?= cc
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror
BIN := mqtt_restart_guard_test
SRCS := test_mqtt_restart_guard.c

.PHONY: all run clean
all: $(BIN)

$(BIN): $(SRCS)
	$(CC) $(CFLAGS) -pthread -o $@ $(SRCS)

run: $(BIN)
	./$(BIN)
	python3 test_source_guard.py

clean:
	rm -f $(BIN)
