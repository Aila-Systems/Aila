#ifndef AILA_DARWIN_RUNTIME_H
#define AILA_DARWIN_RUNTIME_H

#include <errno.h>
#include <stdint.h>
#include <time.h>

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
int64_t aila_darwin_start_worker(uintptr_t entry, void *context, void *core_stack, uintptr_t *handle);
int64_t aila_darwin_wait_worker(uintptr_t handle);
int64_t aila_darwin_retire_worker(uintptr_t handle);
int64_t aila_darwin_wait_word(const void *address, int64_t operation, int64_t value,
                              const struct timespec *interval);

void aila_lock_descriptors(void);
void aila_unlock_descriptors(void);

#endif
