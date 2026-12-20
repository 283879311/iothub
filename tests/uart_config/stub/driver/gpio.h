#pragma once
typedef int gpio_num_t;
enum { GPIO_NUM_17 = 17, GPIO_NUM_18 = 18 };
static inline void gpio_reset_pin(int pin) { (void)pin; }
static inline void gpio_pullup_en(int pin) { (void)pin; }
static inline void gpio_pulldown_dis(int pin) { (void)pin; }
