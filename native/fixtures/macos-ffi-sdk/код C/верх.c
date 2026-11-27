#include <stddef.h>
#include <stdint.h>

int64_t ailang_bytes_v1(const uint8_t *input, size_t size, uint8_t *output, size_t capacity)
{
    if (size > capacity) return -28;
    for (size_t index = 0; index < size; index++)
        output[index] = (uint8_t)(input[index] - 'a' + 'A');
    return (int64_t)size;
}
