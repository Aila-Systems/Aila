#ifndef AILA_DARWIN_RUNTIME_H
#define AILA_DARWIN_RUNTIME_H

#include <errno.h>
#include <stdint.h>

int aila_linux_errno(int error);

static inline int linux_error(void)
{
    return -aila_linux_errno(errno);
}

static inline int64_t status(int64_t result)
{
    return result < 0 ? linux_error() : result;
}

int64_t aila_darwin_socket_call(int64_t a, int64_t b, int64_t c, int64_t d,
                               int64_t e, int64_t f, int64_t service);

#endif
