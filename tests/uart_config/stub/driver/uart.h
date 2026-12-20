#pragma once
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"
#define ESP_ERR_NOT_ALLOWED 0x10D
enum { UART_NUM_1 = 1, UART_HW_FLOWCTRL_DISABLE = 0, UART_PIN_NO_CHANGE = -1, ESP_INTR_FLAG_IRAM = 1 };
typedef enum { UART_SCLK_REF_TICK, UART_SCLK_DEFAULT } uart_sclk_t;
typedef enum { UART_PARITY_DISABLE = 0, UART_PARITY_EVEN = 2, UART_PARITY_ODD = 3 } uart_parity_t;
typedef enum { UART_DATA_5_BITS, UART_DATA_6_BITS, UART_DATA_7_BITS, UART_DATA_8_BITS } uart_word_length_t;
typedef enum { UART_STOP_BITS_1 = 1, UART_STOP_BITS_1_5, UART_STOP_BITS_2 } uart_stop_bits_t;
typedef struct {
    int baud_rate, flow_ctrl;
    uart_sclk_t source_clk;
    uart_parity_t parity;
    uart_word_length_t data_bits;
    uart_stop_bits_t stop_bits;
} uart_config_t;
esp_err_t uart_get_baudrate(int, uint32_t *);
esp_err_t uart_get_word_length(int, uart_word_length_t *);
esp_err_t uart_get_stop_bits(int, uart_stop_bits_t *);
esp_err_t uart_get_parity(int, uart_parity_t *);
esp_err_t uart_param_config(int, const uart_config_t *);
esp_err_t uart_driver_install(int, int, int, int, void *, int);
esp_err_t uart_driver_delete(int);
esp_err_t uart_set_pin(int, int, int, int, int);
esp_err_t uart_flush_input(int);
esp_err_t uart_get_buffered_data_len(int, size_t *);
int uart_read_bytes(int, void *, uint32_t, uint32_t);
int uart_write_bytes(int, const void *, size_t);
esp_err_t uart_get_tx_buffer_free_size(int, size_t *);
