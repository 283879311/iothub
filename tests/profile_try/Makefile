CC ?= cc
MAIN = ../../main
J = ../cmd_net_job
O = ../operation_host
CJSON_DIR ?= ../../managed_components/espressif__cjson/cJSON
CPPFLAGS += -I$(J)/stub -I$(J) -I$(O) -I$(O)/stub -I$(MAIN) -I$(CJSON_DIR) -Ibuild -DAPP_CMD_NET_JOB_TEST=1
CFLAGS += -std=c11 -Wall -Wextra -Werror -O2 -g -pthread
SRC = test_profile.c build/cmd_net_job.c $(J)/job_port_shim.c $(O)/rtos_shim.c $(CJSON_DIR)/cJSON.c \
      $(addprefix $(MAIN)/,cmd_cfg_txn.c cmd_context.c cmd_policy.c cmd_v1.c operation.c operation_state.c)
.PHONY: run
run: build/test_profile
	timeout 20 $<
	python3 contract.py
build/test_profile: $(SRC) build/paths.inc Makefile $(wildcard $(MAIN)/*.h $(J)/stub/*.h)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(SRC) -lm -o $@
build/paths.inc: paths.py $(MAIN)/cmd.c $(MAIN)/config.c
	mkdir -p build
	python3 paths.py > $@
build/cmd_net_job.c: $(MAIN)/cmd_net_job.c
	mkdir -p build
	cp $< $@
