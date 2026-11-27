#include <cstddef>
#include <cstdint>

extern "C" std::int64_t ailang_bytes_v1(
    const std::uint8_t *, std::size_t, std::uint8_t *output, std::size_t capacity)
{
    if (capacity == 0) return -28;
    output[0] = '!';
    return 1;
}
