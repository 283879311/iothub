#pragma once
#include <stdint.h>
typedef struct { uint32_t addr; } ip4_addr_t;
typedef struct { ip4_addr_t ip4; } ip_addr_t;
#define IP_IS_V4(a) ((a) != NULL)
#define ip_2_ip4(a) (&(a)->ip4)
#define ip_addr_copy(dst, src) do { (dst).ip4.addr = (src).ip4.addr; } while (0)
