CC ?= cc
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror
BIN := sta_dns_plan_test
SRCS := test_sta_dns_plan.c ../../main/sta_dns_plan.c

.PHONY: all run clean
all: $(BIN)

$(BIN): $(SRCS) ../../main/sta_dns_plan.h
	$(CC) $(CFLAGS) -I../../main -o $@ $(SRCS)

run: $(BIN)
	./$(BIN)
	python3 test_source_guard.py

clean:
	rm -f $(BIN)
