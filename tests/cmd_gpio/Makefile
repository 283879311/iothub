CC ?= cc
CFLAGS ?= -std=c11 -O2 -g -Wall -Wextra -Werror
CPPFLAGS ?= -Istub -I../operation_host/stub -I../../main

BIN := cmd_gpio_test
SRCS := test_cmd_gpio.c ../../main/cmd_gpio.c
HDRS := ../../main/cmd_gpio.h ../../main/state.h \
        ../operation_host/stub/esp_err.h ../operation_host/stub/driver/gpio.h

.PHONY: all run clean
all: $(BIN)

$(BIN): $(SRCS) $(HDRS)
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $@ $(SRCS)

run: $(BIN)
	./$(BIN)

clean:
	rm -f $(BIN)
