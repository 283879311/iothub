CC ?= cc
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror
CPPFLAGS ?= -I../../main

BIN := mqtt_event_guard_test
SRCS := test_mqtt_event_guard.c ../../main/mqtt_event.c
HDRS := ../../main/mqtt_event.h

.PHONY: all run clean
all: $(BIN)

$(BIN): $(SRCS) $(HDRS)
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $@ $(SRCS)

run: $(BIN)
	./$(BIN)
	# CMD-15 restart singleton guard runs in the same CI step.
	$(MAKE) -C ../mqtt_restart_guard run

clean:
	rm -f $(BIN)
