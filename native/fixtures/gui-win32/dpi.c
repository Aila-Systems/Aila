#include "../../../packages/gui/native/pixel-window-win32.c"

enum { EVENT_X = 13, EVENT_Y = 17, EVENT_WIDTH = 21, EVENT_HEIGHT = 25,
    EVENT_SCALE_TOP = 29, EVENT_SCALE_BOTTOM = 31, EVENT_SURFACE_WIDTH = 33, EVENT_SURFACE_HEIGHT = 37 };

static void check(int condition, const char *message)
{
    if (!condition) { fprintf(stderr, "Win32 DPI: %s\n", message); exit(1); }
}

static void expect_event(uint8_t kind, uint8_t output[64])
{
    const uint8_t next[] = { WINDOW_NEXT };
    check(session.events.length > 0, "missing event");
    check(aila_bytes_v1(next, sizeof next, output, 64) == 45 && output[0] == kind, "event kind");
}

static void expect_resize(uint16_t top, uint16_t bottom, uint32_t width, uint32_t height)
{
    uint8_t output[64];
    expect_event(EVENT_RESIZED, output);
    check(get_u16(output + EVENT_SCALE_TOP) == top && get_u16(output + EVENT_SCALE_BOTTOM) == bottom,
        "effective scale in resize event");
    check(get_u32(output + EVENT_WIDTH) == width && get_u32(output + EVENT_HEIGHT) == height,
        "logical extent in resize event");
    check(get_u32(output + EVENT_SURFACE_WIDTH) == 190 && get_u32(output + EVENT_SURFACE_HEIGHT) == 153,
        "physical extent in resize event");
}

int main(void)
{
    const uint8_t open[] = { WINDOW_OPEN, 101, 0, 0, 0, 81, 0, 0, 0, 3, 0, 2, 0, 3, 0, 'D', 'P', 'I' };
    const uint8_t close[] = { WINDOW_CLOSE };
    uint8_t output[64];
    check(aila_bytes_v1(open, sizeof open, output, WINDOW_OPEN_REPLY) == WINDOW_OPEN_REPLY
        && get_u32(output + 4) == 1, "legacy open reply");
    check(aila_bytes_v1(close, sizeof close, NULL, 0) == 0, "close legacy window");
    check(aila_bytes_v1(open, sizeof open, output, WINDOW_OPEN_SURFACE_REPLY) == WINDOW_OPEN_SURFACE_REPLY,
        "open with exact surface reply");
    check(get_u32(output + 4) == 152 && get_u32(output + 8) == 122
        && get_u16(output + 12) == 3 && get_u16(output + 14) == 2, "initial rounded surface and scale");
    const HWND window = session.window;
    memset(&session.events, 0, sizeof session.events);
    const RECT suggested = { 40, 50, 230, 203 };
    SendMessageW(window, WM_DPICHANGED, MAKEWPARAM(120, 120), (LPARAM)&suggested);
    expect_resize(15, 8, 101, 81);
    RECT applied;
    check(GetWindowRect(window, &applied) && EqualRect(&applied, &suggested), "apply the suggested rectangle");
    SendMessageW(window, WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(150, 75));
    expect_event(EVENT_POINTER_DOWN, output);
    check(get_u32(output + EVENT_X) == 80 && get_u32(output + EVENT_Y) == 40, "pointer at fractional scale");
    SendMessageW(window, WM_DPICHANGED, MAKEWPARAM(144, 144), (LPARAM)&suggested);
    expect_resize(9, 4, 85, 68);
    SendMessageW(window, WM_LBUTTONUP, 0, MAKELPARAM(153, 72));
    expect_event(EVENT_POINTER_UP, output);
    check(get_u32(output + EVENT_X) == 68 && get_u32(output + EVENT_Y) == 32, "pointer after scale-only change");
    check(aila_bytes_v1(close, sizeof close, NULL, 0) == 0, "close HiDPI window");
    puts("PASS Win32 DPI messages: exact scale, rounded logical size, same-size transition and pointer coordinates");
    return 0;
}
