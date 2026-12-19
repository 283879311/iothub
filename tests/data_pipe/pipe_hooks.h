#pragma once
/* Include libc declarations before redirecting calls in the pipe object only.
 * Otherwise a fortified inline memcpy may bypass the pause in test_publication. */
#include <stdlib.h>
#include <string.h>

void *pipe_malloc(size_t size);
void pipe_free(void *ptr);
void *pipe_copy(void *dst, const void *src, size_t size);

#define malloc pipe_malloc
#define free pipe_free
#define memcpy pipe_copy
