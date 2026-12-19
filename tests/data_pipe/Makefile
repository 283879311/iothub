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

# Optional integration test uses the project's managed cJSON sources (after
# IDF configure), or set CJSON_DIR to a local cJSON source directory.
CJSON_DIR ?= ../../managed_components/espressif__cjson/cJSON
ROUTE_SRC = test_route_config.c ../../main/config_apply.c ../../main/cfg_ipv4.c \
            ../../main/cmd_data_routes.c ../../main/cmd_error.c ../../main/data_pipe.c
.PHONY: routes
routes: $(BUILD)/test_route_config
	timeout 30 $<

$(BUILD)/test_route_config: $(ROUTE_SRC) $(CJSON_DIR)/cJSON.c $(wildcard ../../main/*.h stub/*.h stub/*/*.h) Makefile
	mkdir -p $(BUILD)
	$(CC) -Istub -include stub/sdkconfig.h $(CPPFLAGS) -I$(CJSON_DIR) $(CFLAGS) $(filter %.c,$^) -lm -o $@
