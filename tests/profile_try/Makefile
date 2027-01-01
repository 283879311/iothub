CC ?= cc
MAIN = ../../main
J = ../cmd_net_job
O = ../operation_host
CJSON_DIR ?= ../../managed_components/espressif__cjson/cJSON
CPPFLAGS += -I. -I$(J)/stub -I$(J) -I$(O) -I$(O)/stub -I$(MAIN) -I$(CJSON_DIR) -Ibuild -DAPP_CMD_NET_JOB_TEST=1
CFLAGS += -std=c11 -Wall -Wextra -Werror -O2 -g -pthread
SRC = test_profile.c build/cmd_net_job.c $(J)/job_port_shim.c $(O)/rtos_shim.c $(CJSON_DIR)/cJSON.c \
      $(addprefix $(MAIN)/,netcheck_policy.c cmd_cfg_txn.c cmd_context.c cmd_policy.c cmd_v1.c operation.c operation_state.c)
.PHONY: run
run: build/test_profile build/test_monitor
	timeout 20 $<
	timeout 5 build/test_monitor
	python3 contract.py
build/test_profile: $(SRC) build/paths.inc worker_fixture.h Makefile $(wildcard $(MAIN)/*.h $(J)/stub/*.h)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(SRC) -lm -o $@
build/paths.inc: paths.py $(MAIN)/cmd.c $(MAIN)/config.c $(MAIN)/wifi.h
	mkdir -p build
	python3 paths.py > $@
build/cmd_net_job.c: $(MAIN)/cmd_net_job.c
	mkdir -p build
	cp $< $@

build/monitor.inc: monitor.py $(MAIN)/wifi.c $(MAIN)/mqtt.c
	mkdir -p build
	python3 monitor.py > $@
build/test_monitor: test_monitor.c build/monitor.inc $(MAIN)/netcheck_policy.c $(wildcard $(MAIN)/*.h) Makefile
	$(CC) $(CPPFLAGS) $(CFLAGS) test_monitor.c $(MAIN)/netcheck_policy.c $(CJSON_DIR)/cJSON.c -lm -o $@
