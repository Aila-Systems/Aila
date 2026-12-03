#include <cfenv>
#include <cstddef>
#include <cstdio>
#include <cstdint>
#include <string>

static bool report_finalizer;

extern "C" void cpp_report_finalizer() noexcept
{
    report_finalizer = true;
}

__attribute__((destructor))
static void on_library_unload()
{
    if (report_finalizer)
        std::puts("C++ finalizer");
}

extern "C" std::int32_t cpp_text_length(const char *text) noexcept
{
    try {
        return static_cast<std::int32_t>(std::string(text).size());
    } catch (...) {
        return -1;
    }
}

extern "C" double cpp_mixed_sum(std::int32_t integer, float first, double second) noexcept
{
    return static_cast<double>(integer) + first + second;
}

extern "C" float cpp_f32(float value) noexcept
{
    return -value;
}

extern "C" std::int32_t cpp_take_inexact() noexcept
{
    const bool inexact = (std::fetestexcept(FE_INEXACT) & FE_INEXACT) != 0;
    if (std::feclearexcept(FE_INEXACT) != 0)
        return -1;
    return inexact;
}

extern "C" std::uint64_t cpp_sum_eight(
    std::uint64_t a, std::uint64_t b, std::uint64_t c, std::uint64_t d,
    std::uint64_t e, std::uint64_t f, std::uint64_t g, std::uint64_t h) noexcept
{
    return a + b + c + d + e + f + g + h;
}

extern "C" std::int16_t cpp_narrow(std::int8_t first, std::uint16_t second) noexcept
{
    return static_cast<std::int16_t>(first - second);
}

extern "C" void *cpp_reverse_bytes(std::uint8_t *bytes, std::size_t length) noexcept
{
    for (std::size_t index = 0; index < length / 2; index++) {
        const std::uint8_t saved = bytes[index];
        bytes[index] = bytes[length - index - 1];
        bytes[length - index - 1] = saved;
    }
    return bytes;
}
