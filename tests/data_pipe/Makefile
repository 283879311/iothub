# Linux host only. Run from the repository root with make -C tests/data_pipe run.
CC ?= cc
BUILD ?= build
CPPFLAGS += -I../../main -I../netcheck/lifecycle/stub -I../operation_host/stub
CFLAGS += -std=c11 -O2 -g -Wall -Wextra -Werror -pthread $(EXTRA_FLAGS)
HOOKS = -include pipe_hooks.h

.PHONY: run
run: $(BUILD)/test_data_pipe
	timeout 30 $<

$(BUILD)/data_pipe.o: ../../main/data_pipe.c ../../main/data_pipe.h ../../main/mem_guard.h pipe_hooks.h Makefile
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(HOOKS) -c $< -o $@

$(BUILD)/test_data_pipe: test_data_pipe.c $(BUILD)/data_pipe.o ../../main/mqtt_rx.c ../../main/mqtt_rx.h
	$(CC) $(CPPFLAGS) $(CFLAGS) $(filter %.c %.o,$^) -o $@
