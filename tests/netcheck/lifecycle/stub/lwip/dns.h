#pragma once
#include "ip_addr.h"
typedef int err_t;
#define ERR_OK 0
#define ERR_INPROGRESS (-1)
typedef void (*dns_found_callback)(const char *name, const ip_addr_t *ipaddr,
                                   void *arg);
err_t dns_gethostbyname(const char *name, ip_addr_t *addr,
                        dns_found_callback callback, void *arg);
