CC      ?= cc
CFLAGS  ?= -std=c11 -O2 -g -Wall -Wextra -Werror
CPPFLAGS ?= -I../../main

BIN := cleanup_obligation_test
SRCS := test_cleanup_obligation.c ../../main/cleanup_obligation.c
HDRS := ../../main/cleanup_obligation.h

.PHONY: all run clean

all: $(BIN)

$(BIN): $(SRCS) $(HDRS)
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $@ $(SRCS)

run: all
	./$(BIN)

clean:
	rm -f $(BIN)
