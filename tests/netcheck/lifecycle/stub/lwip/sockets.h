#pragma once
#include <sys/socket.h>
#include <sys/select.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <unistd.h>
#include <fcntl.h>
int lwip_socket(int domain, int type, int protocol);
int lwip_fcntl(int fd, int cmd, int val);
int lwip_connect(int fd, const struct sockaddr *addr, socklen_t len);
int lwip_select(int nfds, fd_set *r, fd_set *w, fd_set *e, struct timeval *tv);
int lwip_getsockopt(int fd, int level, int opt, void *val, socklen_t *len);
int lwip_close(int fd);
uint16_t lwip_htons(uint16_t v);
