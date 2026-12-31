#pragma once
#include "../../../uart_config/stub/driver/uart.h"
enum { UART_NUM_2 = 2 };
int uart_tx_chars(int port, const char *bytes, uint32_t length);
