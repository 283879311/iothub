CC ?= cc
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror -pthread
CPPFLAGS ?= -I../lifecycle/stub -I../../operation_host/stub -I../../../main
BUILD := build
BIN := $(BUILD)/netcheck_dns_race_test
OLD_SRC ?= $(BUILD)/netcheck_old_under_test.c
OLD_BIN := $(BUILD)/netcheck_dns_race_old
TSAN_CFLAGS := -std=c11 -O1 -g -Wall -Wextra -Werror -pthread \
               -fsanitize=thread -fno-omit-frame-pointer
TSAN_BIN := $(BUILD)/netcheck_dns_poll_race_tsan
TSAN_OLD_BIN := $(BUILD)/netcheck_dns_poll_race_tsan_old
TSAN_RUN := setarch $(shell uname -m) -R
SRCS := test_netcheck_dns_race.c $(BUILD)/netcheck_under_test.c ../../../main/netcheck_policy.c
HDRS := ../../../main/netcheck.h ../../../main/netcheck_policy.h
.PHONY: all run old tsan tsan-old clean check-src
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
old:
	@test -f "$(OLD_SRC)" || { echo "OLD_SRC not found: $(OLD_SRC)"; exit 1; }
	@if [ "$(OLD_SRC)" != "$(BUILD)/netcheck_old_under_test.c" ]; then \
	  mkdir -p $(BUILD); cp "$(OLD_SRC)" "$(BUILD)/netcheck_old_under_test.c"; fi
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $(OLD_BIN) test_netcheck_dns_race.c \
	  $(BUILD)/netcheck_old_under_test.c ../../../main/netcheck_policy.c
	./$(OLD_BIN)
tsan: check-src
	$(CC) $(CPPFLAGS) $(TSAN_CFLAGS) -o $(TSAN_BIN) test_netcheck_dns_poll_race.c \
	  $(BUILD)/netcheck_under_test.c ../../../main/netcheck_policy.c
	TSAN_OPTIONS=halt_on_error=1:exitcode=66 $(TSAN_RUN) $(TSAN_BIN)
tsan-old:
	@test -f "$(OLD_SRC)" || { echo "OLD_SRC not found: $(OLD_SRC)"; exit 1; }
	@mkdir -p $(BUILD); cp "$(OLD_SRC)" "$(BUILD)/netcheck_poll_old.c"
	$(CC) $(CPPFLAGS) $(TSAN_CFLAGS) -o $(TSAN_OLD_BIN) test_netcheck_dns_poll_race.c \
	  $(BUILD)/netcheck_poll_old.c ../../../main/netcheck_policy.c
	@TSAN_OPTIONS=halt_on_error=1:exitcode=66 $(TSAN_RUN) $(TSAN_OLD_BIN); rc=$$?; \
	  if [ $$rc -eq 0 ]; then echo "OLD_TSAN_UNEXPECTED_PASS"; exit 1; fi; \
	  echo "OLD_TSAN_FAIL_AS_EXPECTED rc=$$rc"
clean:
	rm -rf $(BUILD)
