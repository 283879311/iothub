#pragma once
#include <arpa/inet.h>
typedef struct { uint32_t addr; } ip4_addr_t;
#define ip4_addr_isany_val(ip) ((ip).addr == 0)
#define ip4addr_aton(s, ip) inet_pton(AF_INET, (s), &(ip)->addr)
