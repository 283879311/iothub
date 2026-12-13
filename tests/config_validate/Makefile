CC ?= cc
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror
BIN := config_validate_test
SRCS := test_cfg_ipv4.c ../../main/cfg_ipv4.c

.PHONY: all run clean
all: $(BIN)

$(BIN): $(SRCS) ../../main/cfg_ipv4.h
	$(CC) $(CFLAGS) -I../../main -o $@ $(SRCS)

run: $(BIN)
	./$(BIN)

clean:
	rm -f $(BIN)
