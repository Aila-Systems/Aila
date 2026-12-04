#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

int64_t aila_bytes_v1(const uint8_t *input, size_t size, uint8_t *output, size_t capacity)
{
    if (size != 18 || input[0] != 0x44) return -EINVAL;
    if (input[1] == 3) {
        const uint8_t started[] = {0, 42};
        if (capacity < sizeof(started)) return -ENOSPC;
        memcpy(output, started, sizeof(started));
        return sizeof(started);
    }
    if (input[1] == 8) {
        const uint8_t constraint[] = {4, 1, 0x13, 0x08, 0, 0, 0, 0, 0, 0, 5, 0, 0, 0, '2', '3', '5', '0', '5'};
        if (capacity < sizeof(constraint)) return -ENOSPC;
        memcpy(output, constraint, sizeof(constraint));
        return sizeof(constraint);
    }
    if (input[1] == 10 && capacity != 0) {
        output[0] = 255;
        return 1;
    }
    return -EINVAL;
}
