#ifndef AILA_FFI_ABI_H
#define AILA_FFI_ABI_H

#include <stdint.h>

enum { AILA_FFI_EXIT = 0 };

typedef int64_t (*aila_ffi_dispatch_fn)(int64_t operation, int64_t first, int64_t second, int64_t *core);

#endif
