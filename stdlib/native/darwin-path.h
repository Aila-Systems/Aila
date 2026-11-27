#ifndef AILANG_DARWIN_PATH_H
#define AILANG_DARWIN_PATH_H

#include <errno.h>
#include <mach-o/dyld.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

// dyld's path may name a symlink. Load companions from the real executable.
static inline int ailang_darwin_executable(char *output, size_t capacity)
{
    char path[4096];
    uint32_t length = sizeof(path);
    if (_NSGetExecutablePath(path, &length) != 0) {
        errno = ENAMETOOLONG;
        return -1;
    }
    char *resolved = realpath(path, NULL);
    if (resolved == NULL)
        return -1;
    const size_t size = strlen(resolved);
    if (size < capacity)
        memcpy(output, resolved, size + 1);
    free(resolved);
    if (size >= capacity) {
        errno = ENAMETOOLONG;
        return -1;
    }
    return (int)size;
}

#endif
