CC ?= cc
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror -pthread
CPPFLAGS ?= -Istub -I../../operation_host/stub -I../../../main
BUILD := build
BIN := $(BUILD)/netcheck_lifecycle_test
SRCS := test_netcheck_lifecycle.c $(BUILD)/netcheck_under_test.c ../../../main/netcheck_policy.c
HDRS := ../../../main/netcheck.h ../../../main/netcheck_policy.h
.PHONY: all run clean check-src
all: $(BIN)
$(BUILD)/netcheck_under_test.c: ../../../main/netcheck.c
	mkdir -p $(BUILD)
	cp $< $@
$(BIN): $(SRCS) $(HDRS)
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $@ $(SRCS)
check-src: $(BUILD)/netcheck_under_test.c
	@a=$$(sha256sum ../../../main/netcheck.c | cut -d' ' -f1); b=$$(sha256sum $(BUILD)/netcheck_under_test.c | cut -d' ' -f1); \
	  if [ "$$a" != "$$b" ]; then echo "source copy mismatch"; exit 1; fi; \
	  echo "source copy matches main/netcheck.c ($$a)"
run: check-src $(BIN)
	./$(BIN)
clean:
	rm -rf $(BUILD)
