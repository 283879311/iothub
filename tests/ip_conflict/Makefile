CC ?= cc
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror
BIN := ip_conflict_test
SRCS := test_ip_conflict.c ../../main/ip_conflict.c

.PHONY: all run clean
all: $(BIN)

$(BIN): $(SRCS) ../../main/ip_conflict.h
	$(CC) $(CFLAGS) -I../../main -o $@ $(SRCS)

run: $(BIN)
	./$(BIN)
	python3 test_source_guard.py

clean:
	rm -f $(BIN)
