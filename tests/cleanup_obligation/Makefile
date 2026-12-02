CC      ?= cc
CFLAGS  ?= -std=c11 -O2 -g -Wall -Wextra -Werror
CPPFLAGS ?= -I../../main
DEFS    := -DCLEANUP_OBLIGATION_TEST=1

BIN := cleanup_obligation_test
SRCS := test_cleanup_obligation.c ../../main/cleanup_obligation.c
HDRS := ../../main/cleanup_obligation.h

.PHONY: all run clean

all: $(BIN)

$(BIN): $(SRCS) $(HDRS)
	$(CC) $(CPPFLAGS) $(DEFS) $(CFLAGS) -o $@ $(SRCS)

run: all
	./$(BIN)

clean:
	rm -f $(BIN)
