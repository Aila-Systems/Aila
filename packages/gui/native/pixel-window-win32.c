#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <windowsx.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>
#include "window-wire.h"
#include "window-ime-win32.h"

/* The protocol uses Unix-style error numbers, independently of the Win32 CRT. */
enum { DENIED = 1, MISSING = 2, IO_ERROR = 5, CLOSED = 9, RETRY = 11,
    OUT_OF_MEMORY = 12, BUSY = 16, NO_DISPLAY = 19, INVALID = 22,
    OUT_OF_SPACE = 28, UNSUPPORTED = 38, OVERFLOW = 75 };
enum { TIMER_SLOTS = 64, MAX_TIMER_DELAY = 600000, WHEEL_STEP_PIXELS = 40 };

typedef struct {
    int (WINAPI *present)(HDC, int, int, DWORD, DWORD, int, int, UINT, UINT,
        const void *, const BITMAPINFO *, UINT);
    HBITMAP (WINAPI *bitmap)(HDC, const BITMAPINFO *, UINT, void **, HANDLE, DWORD);
    HDC (WINAPI *copy_context)(HDC);
    HGDIOBJ (WINAPI *select)(HDC, HGDIOBJ);
    BOOL (WINAPI *copy)(HDC, int, int, int, int, HDC, int, int, DWORD);
    BOOL (WINAPI *flush)(void);
    BOOL (WINAPI *free_bitmap)(HGDIOBJ);
    BOOL (WINAPI *free_context)(HDC);
} WindowGdi;

static WindowGdi gdi;

static int load_gdi(void)
{
    if (gdi.present) return 1;
    const HMODULE library = LoadLibraryExW(L"gdi32.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!library) return 0;
    WindowGdi next;
#define LOAD_GDI(field, name) do { \
    const FARPROC symbol = GetProcAddress(library, name); \
    if (!symbol) { FreeLibrary(library); return 0; } \
    memcpy(&next.field, &symbol, sizeof(next.field)); \
} while (0)
    LOAD_GDI(present, "SetDIBitsToDevice");
    LOAD_GDI(bitmap, "CreateDIBSection");
    LOAD_GDI(copy_context, "CreateCompatibleDC");
    LOAD_GDI(select, "SelectObject");
    LOAD_GDI(copy, "BitBlt");
    LOAD_GDI(flush, "GdiFlush");
    LOAD_GDI(free_bitmap, "DeleteObject");
    LOAD_GDI(free_context, "DeleteDC");
#undef LOAD_GDI
    gdi = next;
    return 1;
}

static const wchar_t window_class[] = L"AilaPixelWindow";
static DWORD owner_thread;
static uint32_t last_window_id, last_timer_id;
static struct {
    HWND window;
    EventQueue events;
    uint8_t *frame;
    uint32_t id, width, height, frame_width, frame_height;
    uint32_t logical_width, logical_height;
    WindowScale application_scale, surface_scale;
    int track_dpi, setting_surface;
    uint32_t timers[TIMER_SLOTS];
    int destroyed, press_ready;
    POINT press_at;
    wchar_t high_surrogate;
    Win32Ime ime;
} session;

static void enqueue(WindowEvent event)
{
    event.at_millis = GetTickCount64();
    queue_window_event(&session.events, event);
}

static int valid_surface(uint32_t width, uint32_t height)
{
    return width && height && width <= 10000 && height <= 10000
        && (uint64_t)width * height <= 16777216;
}

static WindowScale screen_scale(WindowScale application, UINT dpi)
{
    const uint32_t factor = scale_gcd(dpi, USER_DEFAULT_SCREEN_DPI);
    return window_scale(application.top * (dpi / factor), application.bottom * (USER_DEFAULT_SCREEN_DPI / factor));
}

static uint32_t physical_length(uint32_t logical, WindowScale scale)
{
    return (logical * scale.top + scale.bottom - 1) / scale.bottom;
}

static uint32_t logical_length(uint32_t physical, WindowScale scale)
{
    return (physical * scale.bottom + scale.top - 1) / scale.top;
}

static void publish_resize(uint32_t width, uint32_t height, uint32_t logical_width, uint32_t logical_height)
{
    session.width = width;
    session.height = height;
    session.logical_width = logical_width;
    session.logical_height = logical_height;
    enqueue((WindowEvent){ .kind = EVENT_RESIZED,
        .width = logical_width, .height = logical_height,
        .surface_width = width, .surface_height = height, .scale = session.surface_scale });
}

static void resize_surface(uint32_t width, uint32_t height)
{
    if (session.setting_surface || (session.width == width && session.height == height)) return;
    if (!valid_surface(width, height)) { session.events.overflow = 1; return; }
    publish_resize(width, height, logical_length(width, session.surface_scale), logical_length(height, session.surface_scale));
}

static uint32_t logical_length_after_dpi(uint32_t physical, uint32_t previous, WindowScale scale)
{
    const uint32_t expected = physical_length(previous, scale);
    /* A suggested rectangle can round a logical edge by one device pixel. */
    if (physical + 1 >= expected && physical <= expected + 1) return previous;
    return logical_length(physical, scale);
}

static int client_surface(HWND window, uint32_t *width, uint32_t *height)
{
    RECT rect;
    if (!GetClientRect(window, &rect) || rect.right <= 0 || rect.bottom <= 0) return 0;
    *width = (uint32_t)rect.right;
    *height = (uint32_t)rect.bottom;
    return valid_surface(*width, *height);
}

static void change_dpi(HWND window, UINT dpi, const RECT *suggested)
{
    if (!session.track_dpi || session.setting_surface || !dpi || !suggested) return;
    const WindowScale scale = screen_scale(session.application_scale, dpi);
    if (!scale.top) { session.events.overflow = 1; return; }
    if (same_window_scale(session.surface_scale, scale)) return;
    const int64_t outer_width = (int64_t)suggested->right - suggested->left;
    const int64_t outer_height = (int64_t)suggested->bottom - suggested->top;
    if (outer_width <= 0 || outer_width > INT_MAX || outer_height <= 0 || outer_height > INT_MAX) {
        session.events.overflow = 1;
        return;
    }
    session.setting_surface = 1;
    const BOOL positioned = SetWindowPos(window, NULL, suggested->left, suggested->top,
        (int)outer_width, (int)outer_height, SWP_NOZORDER | SWP_NOACTIVATE);
    session.setting_surface = 0;
    uint32_t width, height;
    if (!positioned || !client_surface(window, &width, &height)) { session.events.overflow = 1; return; }
    session.surface_scale = scale;
    publish_resize(width, height, logical_length_after_dpi(width, session.logical_width, scale),
        logical_length_after_dpi(height, session.logical_height, scale));
}

static BITMAPINFO bitmap_info(uint32_t width, uint32_t height)
{
    return (BITMAPINFO){ .bmiHeader = { .biSize = sizeof(BITMAPINFOHEADER),
        .biWidth = (LONG)width, .biHeight = -(LONG)height,
        .biPlanes = 1, .biBitCount = 32, .biCompression = BI_RGB } };
}

static void paint_frame(HWND window)
{
    PAINTSTRUCT paint;
    HDC dc = BeginPaint(window, &paint);
    if (!session.frame || session.frame_width < session.width || session.frame_height < session.height)
        FillRect(dc, &paint.rcPaint, GetSysColorBrush(COLOR_WINDOW));
    if (session.frame) {
        const BITMAPINFO info = bitmap_info(session.frame_width, session.frame_height);
        gdi.present(dc, 0, 0, session.frame_width, session.frame_height, 0, 0, 0,
            session.frame_height, session.frame, &info, DIB_RGB_COLORS);
    }
    EndPaint(window, &paint);
}

static uint32_t modifiers(void)
{
    return (GetKeyState(VK_SHIFT) < 0 ? 1u : 0u)
        | (GetKeyState(VK_CONTROL) < 0 ? 4u : 0u)
        | (GetKeyState(VK_MENU) < 0 ? 8u : 0u);
}

static const char *key_name(WPARAM key)
{
    switch (key) {
    case VK_BACK: return "BackSpace";
    case VK_TAB: return "Tab";
    case VK_RETURN: return "Return";
    case VK_ESCAPE: return "Escape";
    case VK_SPACE: return "space";
    case VK_PRIOR: return "Page_Up";
    case VK_NEXT: return "Page_Down";
    case VK_END: return "End";
    case VK_HOME: return "Home";
    case VK_LEFT: return "Left";
    case VK_UP: return "Up";
    case VK_RIGHT: return "Right";
    case VK_DOWN: return "Down";
    case VK_INSERT: return "Insert";
    case VK_DELETE: return "Delete";
    case VK_SHIFT: return "Shift_L";
    case VK_CONTROL: return "Control_L";
    case VK_MENU: return "Alt_L";
    case VK_F1: return "F1";
    case VK_F2: return "F2";
    case VK_F3: return "F3";
    case VK_F4: return "F4";
    case VK_F5: return "F5";
    case VK_F6: return "F6";
    default: return NULL;
    }
}

static void keyboard_event(UINT message, WPARAM key, LPARAM details)
{
    WindowEvent event = { .kind = (message == WM_KEYDOWN || message == WM_SYSKEYDOWN)
        ? EVENT_KEY_DOWN : EVENT_KEY_UP, .detail = (uint32_t)((details >> 16) & 0x1ff),
        .modifiers = modifiers(), .x = key == VK_PROCESSKEY };
    const char *name = key_name(key);
    if (name) strcpy(event.key, name);
    else if (key >= 'A' && key <= 'Z')
        event.key[0] = (char)(key + ((event.modifiers & 1) ? 0 : 'a' - 'A'));
    else if (key >= '0' && key <= '9') event.key[0] = (char)key;
    else snprintf(event.key, sizeof(event.key), "Key_0x%08lx", (unsigned long)key);
    enqueue(event);
}

static void character_event(wchar_t character)
{
    if (character >= 0xd800 && character <= 0xdbff) {
        session.high_surrogate = character;
        return;
    }
    wchar_t units[2] = { character, 0 };
    int length = 1;
    if (character >= 0xdc00 && character <= 0xdfff && session.high_surrogate) {
        units[0] = session.high_surrogate;
        units[1] = character;
        length = 2;
    }
    session.high_surrogate = 0;
    if (character < 32 || character == 127) return;
    WindowEvent event = { .kind = EVENT_TEXT_COMMITTED };
    const int written = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, units, length,
        event.text, sizeof(event.text) - 1, NULL, NULL);
    if (written > 0) enqueue(event);
}

static void pointer_event(HWND window, UINT message, WPARAM flags, LPARAM packed)
{
    POINT point = { GET_X_LPARAM(packed), GET_Y_LPARAM(packed) };
    WindowEvent event = { .kind = EVENT_POINTER_MOVE, .modifiers = modifiers() };
    if (message == WM_MOUSEWHEEL || message == WM_MOUSEHWHEEL) {
        ScreenToClient(window, &point);
        const int steps = GET_WHEEL_DELTA_WPARAM(flags);
        const int delta = steps * WHEEL_STEP_PIXELS / WHEEL_DELTA;
        if (!delta) return;
        event.kind = EVENT_WHEEL;
        if (message == WM_MOUSEHWHEEL) event.wheel_x = delta;
        else event.wheel_y = -delta;
    } else if (message != WM_MOUSEMOVE) {
        event.kind = (message == WM_LBUTTONDOWN || message == WM_MBUTTONDOWN
            || message == WM_RBUTTONDOWN || message == WM_XBUTTONDOWN) ? EVENT_POINTER_DOWN : EVENT_POINTER_UP;
        if (message == WM_LBUTTONDOWN || message == WM_LBUTTONUP) event.detail = 1;
        else if (message == WM_MBUTTONDOWN || message == WM_MBUTTONUP) event.detail = 2;
        else if (message == WM_RBUTTONDOWN || message == WM_RBUTTONUP) event.detail = 3;
        else event.detail = GET_XBUTTON_WPARAM(flags) == XBUTTON1 ? 4 : 5;
    }
    event.x = (int32_t)((int64_t)point.x * session.surface_scale.bottom / session.surface_scale.top);
    event.y = (int32_t)((int64_t)point.y * session.surface_scale.bottom / session.surface_scale.top);
    ClientToScreen(window, &point);
    event.root_x = point.x;
    event.root_y = point.y;
    enqueue(event);
}

static int timer_index(uint32_t id)
{
    if (id) for (int index = 0; index < TIMER_SLOTS; ++index)
        if (session.timers[index] == id) return index;
    return -1;
}

static LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM first, LPARAM second)
{
    switch (message) {
    case WM_NCCALCSIZE: return 0;
    case WM_NCHITTEST: return HTCLIENT;
    case WM_ERASEBKGND: return 1;
    case WM_PAINT: paint_frame(window); return 0;
    case WM_SIZE:
        if (first != SIZE_MINIMIZED) resize_surface(LOWORD(second), HIWORD(second));
        return 0;
    case WM_DPICHANGED:
        change_dpi(window, LOWORD(first), (const RECT *)second);
        return 0;
    case WM_CLOSE: enqueue((WindowEvent){ .kind = EVENT_CLOSE_REQUESTED }); return 0;
    case WM_DESTROY: session.destroyed = 1; enqueue((WindowEvent){ .kind = EVENT_CLOSED }); return 0;
    case WM_SETFOCUS:
        session.ime.focused = 1;
        if (session.ime.caret_visible && load_ime()) place_ime(&session.ime, window, 1);
        enqueue((WindowEvent){ .kind = EVENT_FOCUS_ENTERED });
        return 0;
    case WM_KILLFOCUS:
        session.high_surrogate = 0;
        session.ime.focused = 0;
        if (load_ime()) reset_ime(&session.ime, window);
        enqueue((WindowEvent){ .kind = EVENT_FOCUS_LEFT });
        return 0;
    case WM_MOUSEMOVE: case WM_LBUTTONDOWN: case WM_LBUTTONUP:
    case WM_MBUTTONDOWN: case WM_MBUTTONUP: case WM_RBUTTONDOWN: case WM_RBUTTONUP:
    case WM_XBUTTONDOWN: case WM_XBUTTONUP: case WM_MOUSEWHEEL: case WM_MOUSEHWHEEL:
        pointer_event(window, message, first, second);
        return message == WM_XBUTTONDOWN || message == WM_XBUTTONUP;
    case WM_KEYDOWN: case WM_KEYUP: keyboard_event(message, first, second); return 0;
    case WM_SYSKEYDOWN: case WM_SYSKEYUP: keyboard_event(message, first, second); break;
    case WM_CHAR:
        if (!session.ime.resetting) character_event((wchar_t)first);
        return 0;
    case WM_IME_SETCONTEXT:
        if (load_ime()) second &= ~(LPARAM)ISC_SHOWUICOMPOSITIONWINDOW;
        break;
    case WM_IME_STARTCOMPOSITION:
        if (!load_ime()) break;
        begin_ime(&session.ime, window);
        return 0;
    case WM_IME_COMPOSITION:
        if (!load_ime()) break;
        update_ime(&session.ime, window, second, enqueue, &session.events.overflow);
        return 0;
    case WM_IME_ENDCOMPOSITION:
        end_ime(&session.ime, enqueue);
        break;
    case WM_IME_NOTIFY:
        if (first == IMN_OPENCANDIDATE && load_ime()) place_ime(&session.ime, window, (DWORD)second);
        break;
    case WM_IME_CHAR:
        if (load_ime()) return 0; /* The result string is delivered in WM_IME_COMPOSITION. */
        break;
    case WM_TIMER: {
        const int index = timer_index((uint32_t)first);
        if (index >= 0) {
            KillTimer(window, first);
            session.timers[index] = 0;
            enqueue((WindowEvent){ .kind = EVENT_TIMER_FIRED, .detail = (uint32_t)first });
        }
        return 0;
    }
    }
    return DefWindowProcW(window, message, first, second);
}

static int64_t open_window(const uint8_t *input, size_t count, uint8_t *output, size_t capacity)
{
    if (session.window) return -BUSY;
    if (count < 15 || capacity < WINDOW_OPEN_REPLY) return -INVALID;
    const uint32_t width = get_u32(input + 1), height = get_u32(input + 5);
    const uint16_t top = get_u16(input + 9), bottom = get_u16(input + 11), title_size = get_u16(input + 13);
    if (!width || !height || width > 10000 || height > 10000 || !top || top > 1024
        || !bottom || bottom > 1024 || !title_size || title_size > 256 || count != 15u + title_size
        || memchr(input + 15, 0, title_size)) return -INVALID;
    const WindowScale requested = { top, bottom };
    const uint32_t pixel_width = physical_length(width, requested);
    const uint32_t pixel_height = physical_length(height, requested);
    if (!valid_surface(pixel_width, pixel_height)) return -INVALID;
    wchar_t title[257];
    const int units = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)input + 15,
        title_size, title, 256);
    if (!units) return -INVALID;
    title[units] = 0;
    if (last_window_id == UINT32_MAX) return -OVERFLOW;
    if (!load_gdi()) return -UNSUPPORTED;
    HINSTANCE instance = GetModuleHandleW(NULL);
    if (!owner_thread) {
        const WNDCLASSW definition = { .lpfnWndProc = window_proc, .hInstance = instance,
            .lpszClassName = window_class, .hCursor = LoadCursorW(NULL, MAKEINTRESOURCEW(32512)) };
        if (!RegisterClassW(&definition)) return -NO_DISPLAY;
        owner_thread = GetCurrentThreadId();
    }
    session.width = pixel_width;
    session.height = pixel_height;
    session.logical_width = width;
    session.logical_height = height;
    session.application_scale = requested;
    session.surface_scale = requested;
    session.track_dpi = capacity >= WINDOW_OPEN_SURFACE_REPLY;
    session.setting_surface = 1;
    session.id = ++last_window_id;
    enqueue((WindowEvent){ .kind = EVENT_OPENED });
    DPI_AWARENESS_CONTEXT previous_awareness = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    session.window = CreateWindowExW(0, window_class, title,
        WS_POPUP | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX,
        CW_USEDEFAULT, CW_USEDEFAULT, pixel_width, pixel_height, NULL, NULL, instance, NULL);
    int64_t result = -NO_DISPLAY;
    if (session.window) {
        const UINT native_dpi = session.track_dpi ? GetDpiForWindow(session.window) : USER_DEFAULT_SCREEN_DPI;
        const WindowScale scale = screen_scale(requested, native_dpi ? native_dpi : USER_DEFAULT_SCREEN_DPI);
        result = -INVALID;
        if (scale.top) {
            const uint32_t native_width = physical_length(width, scale);
            const uint32_t native_height = physical_length(height, scale);
            if (valid_surface(native_width, native_height)
                && ((native_width == pixel_width && native_height == pixel_height)
                    || SetWindowPos(session.window, NULL, 0, 0, (int)native_width, (int)native_height,
                        SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE))
                && client_surface(session.window, &session.width, &session.height)) {
                session.surface_scale = scale;
                session.setting_surface = 0;
                ShowWindow(session.window, SW_SHOW);
                result = encode_window_open(output, capacity, session.id, 1, session.width, session.height, session.surface_scale);
            }
        }
        if (result < 0) DestroyWindow(session.window);
    }
    if (previous_awareness) SetThreadDpiAwarenessContext(previous_awareness);
    if (result < 0) memset(&session, 0, sizeof(session));
    return result;
}

static int64_t present_window(const uint8_t *input, size_t count)
{
    if (count < 9 || get_u32(input + 1) != session.width || get_u32(input + 5) != session.height)
        return -INVALID;
    const size_t size = (size_t)session.width * session.height * 4;
    if (count != size + 9) return -INVALID;
    if (session.frame_width != session.width || session.frame_height != session.height) {
        uint8_t *frame = realloc(session.frame, size);
        if (!frame) return -OUT_OF_MEMORY;
        session.frame = frame;
        session.frame_width = session.width;
        session.frame_height = session.height;
    }
    const COLORREF background = GetSysColor(COLOR_WINDOW);
    for (size_t offset = 0; offset < size; offset += 4) {
        const uint8_t *pixel = input + 9 + offset;
        const unsigned alpha = pixel[3], remaining = 255 - alpha;
        session.frame[offset] = (uint8_t)((pixel[2] * alpha + GetBValue(background) * remaining + 127) / 255);
        session.frame[offset + 1] = (uint8_t)((pixel[1] * alpha + GetGValue(background) * remaining + 127) / 255);
        session.frame[offset + 2] = (uint8_t)((pixel[0] * alpha + GetRValue(background) * remaining + 127) / 255);
        session.frame[offset + 3] = 0;
    }
    InvalidateRect(session.window, NULL, FALSE);
    return 0;
}

static void dispatch(MSG *message)
{
    TranslateMessage(message);
    DispatchMessageW(message);
}

static int64_t pump_window(void)
{
    MSG message;
    for (unsigned count = 0; count < 32 && PeekMessageW(&message, session.window, 0, 0, PM_REMOVE); ++count)
        dispatch(&message);
    UpdateWindow(session.window);
    return 0;
}

static int64_t capture_window(uint8_t *output, size_t capacity)
{
    pump_window();
    const size_t size = (size_t)session.width * session.height * 4;
    if (capacity < size) return -WINDOW_NO_BUFFER;
    HDC client = GetDC(session.window);
    if (!client) return -IO_ERROR;
    const BITMAPINFO info = bitmap_info(session.width, session.height);
    void *pixels = NULL;
    HBITMAP bitmap = gdi.bitmap(client, &info, DIB_RGB_COLORS, &pixels, NULL, 0);
    HDC copy = gdi.copy_context(client);
    HGDIOBJ previous = bitmap && copy ? gdi.select(copy, bitmap) : NULL;
    const BOOL read = previous && gdi.copy(copy, 0, 0, session.width, session.height, client, 0, 0, SRCCOPY);
    if (read) {
        gdi.flush();
        const uint8_t *source = pixels;
        for (size_t offset = 0; offset < size; offset += 4) {
            output[offset] = source[offset + 2];
            output[offset + 1] = source[offset + 1];
            output[offset + 2] = source[offset];
            output[offset + 3] = 255;
        }
    }
    if (previous) gdi.select(copy, previous);
    if (bitmap) gdi.free_bitmap(bitmap);
    if (copy) gdi.free_context(copy);
    ReleaseDC(session.window, client);
    return read ? (int64_t)size : -IO_ERROR;
}

static int64_t dequeue_event(uint8_t *output, size_t capacity)
{
    EventQueue *queue = &session.events;
    for (;;) {
        if (queue->overflow) { queue->overflow = 0; return -WINDOW_NO_BUFFER; }
        if (!queue->length) return session.destroyed ? -CLOSED : 0;
        const WindowEvent *event = &queue->entries[queue->head];
        if (event->kind != EVENT_RESIZED || (event->surface_width == session.width
            && event->surface_height == session.height && same_window_scale(event->scale, session.surface_scale))) {
            const int64_t length = encode_window_event(event, session.id,
                session.surface_scale, output, capacity);
            if (length < 0) return length;
            session.press_ready = event->kind == EVENT_POINTER_DOWN && event->detail == 1;
            session.press_at = (POINT){ event->root_x, event->root_y };
            queue->head = (queue->head + 1) % 64;
            --queue->length;
            return length;
        }
        queue->head = (queue->head + 1) % 64;
        --queue->length;
    }
}

static int64_t wait_event(uint8_t *output, size_t capacity, int timeout)
{
    int64_t result = dequeue_event(output, capacity);
    const uint64_t started = GetTickCount64();
    while (!result) {
        MSG message;
        if (timeout < 0) {
            if (GetMessageW(&message, session.window, 0, 0) <= 0) return -CLOSED;
            dispatch(&message);
        } else if (PeekMessageW(&message, NULL, 0, 0, PM_REMOVE)) {
            if (message.message == WM_QUIT) return -CLOSED;
            dispatch(&message);
        } else {
            const uint64_t elapsed = GetTickCount64() - started;
            if (elapsed >= (uint64_t)timeout) return 0;
            const DWORD remaining = (DWORD)((uint64_t)timeout - elapsed);
            const DWORD ready = MsgWaitForMultipleObjectsEx(0, NULL, remaining, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
            if (ready == WAIT_TIMEOUT) return 0;
            if (ready == WAIT_FAILED) return -IO_ERROR;
        }
        result = dequeue_event(output, capacity);
        if (!result && timeout >= 0 && GetTickCount64() - started >= (uint64_t)timeout) return 0;
    }
    return result;
}

static int64_t start_timer(uint32_t delay, uint8_t *output, size_t capacity)
{
    if (!delay || delay > MAX_TIMER_DELAY || capacity < 4) return -INVALID;
    if (last_timer_id == UINT32_MAX) return -OVERFLOW;
    for (int index = 0; index < TIMER_SLOTS; ++index) {
        if (session.timers[index]) continue;
        if (!SetTimer(session.window, last_timer_id + 1u, delay, NULL)) return -OUT_OF_MEMORY;
        session.timers[index] = ++last_timer_id;
        put_u32(output, last_timer_id);
        return 4;
    }
    return -OUT_OF_SPACE;
}

static int64_t cancel_timer(uint32_t id)
{
    if (!id) return -INVALID;
    const int index = timer_index(id);
    if (index < 0) return -MISSING;
    KillTimer(session.window, id);
    session.timers[index] = 0;
    return 0;
}

static int64_t begin_drag(WPARAM edge)
{
    if (!session.press_ready) return -INVALID;
    session.press_ready = 0;
    ReleaseCapture();
    return PostMessageW(session.window, WM_NCLBUTTONDOWN, edge,
        MAKELPARAM(session.press_at.x, session.press_at.y)) ? 0 : -IO_ERROR;
}

static int64_t set_clipboard(const uint8_t *input, size_t count)
{
    if (count < 3) return -INVALID;
    const uint16_t length = get_u16(input + 1);
    if (count != 3u + length || memchr(input + 3, 0, length)) return -INVALID;
    const char *content = (const char *)input + 3;
    int units = 0;
    if (length) {
        units = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, content, length, NULL, 0);
        if (!units) return -INVALID;
    }
    HGLOBAL data = GlobalAlloc(GMEM_MOVEABLE, (size_t)(units + 1) * sizeof(wchar_t));
    if (!data) return -OUT_OF_MEMORY;
    wchar_t *text = GlobalLock(data);
    if (!text) { GlobalFree(data); return -IO_ERROR; }
    if (units && MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, content, length, text, units) != units) {
        GlobalUnlock(data); GlobalFree(data); return -INVALID;
    }
    text[units] = 0;
    GlobalUnlock(data);
    if (!OpenClipboard(session.window)) { GlobalFree(data); return -RETRY; }
    const HANDLE transferred = EmptyClipboard() ? SetClipboardData(CF_UNICODETEXT, data) : NULL;
    CloseClipboard();
    if (!transferred) { GlobalFree(data); return -IO_ERROR; }
    return 0;
}

static int64_t clipboard_utf8(HGLOBAL data, uint8_t *output, size_t capacity)
{
    const size_t limit = GlobalSize(data) / sizeof(wchar_t);
    const wchar_t *text = GlobalLock(data);
    if (!text) return -IO_ERROR;
    const wchar_t *end = wmemchr(text, 0, limit);
    int64_t result = -INVALID;
    if (end == text) result = 0;
    else if (end && end - text <= INT_MAX) {
        const int length = (int)(end - text);
        const int bytes = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, text,
            length, NULL, 0, NULL, NULL);
        if (bytes > 0) {
            if ((size_t)bytes > capacity) result = -WINDOW_NO_BUFFER;
            else if (WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, text, length,
                (char *)output, bytes, NULL, NULL) == bytes) result = bytes;
        }
    }
    GlobalUnlock(data);
    return result;
}

static int64_t get_clipboard(uint8_t *output, size_t capacity)
{
    if (!OpenClipboard(session.window)) return -RETRY;
    HGLOBAL data = GetClipboardData(CF_UNICODETEXT);
    const int64_t result = data ? clipboard_utf8(data, output, capacity) : 0;
    CloseClipboard();
    return result;
}

static int64_t publish_ime_caret(const uint8_t *input, size_t count)
{
    if (count != 9) return -INVALID;
    const uint32_t left = get_u16(input + 1), top = get_u16(input + 3);
    const uint32_t right = left + get_u16(input + 5), bottom = top + get_u16(input + 7);
    if (right > session.width || bottom > session.height) return -INVALID;
    if (!load_ime()) return -UNSUPPORTED;
    set_ime_caret(&session.ime, session.window, (RECT){ left, top, right, bottom });
    return 0;
}

__declspec(dllexport) int64_t aila_bytes_v1(const uint8_t *input, size_t count,
    uint8_t *output, size_t capacity)
{
    if (!input || !count || (capacity && !output)) return -INVALID;
    if (owner_thread && owner_thread != GetCurrentThreadId()) return -DENIED;
    if (input[0] == WINDOW_OPEN) return open_window(input, count, output, capacity);
    if (input[0] == WINDOW_CLOSE && count == 1) {
        if (session.window && !session.destroyed && !DestroyWindow(session.window)) return -IO_ERROR;
        free(session.frame);
        memset(&session, 0, sizeof(session));
        return 0;
    }
    if (!session.window) return -CLOSED;
    if (input[0] == WINDOW_NEXT && count == 1) return wait_event(output, capacity, -1);
    if (input[0] == WINDOW_WAIT_EVENT && count == 5) {
        const uint32_t timeout = get_u32(input + 1);
        if (timeout > WINDOW_MAX_WAIT) return -INVALID;
        return wait_event(output, capacity, (int)timeout);
    }
    if (session.destroyed) return -CLOSED;
    if ((input[0] == WINDOW_GPU_ENABLE && count == 1) || input[0] == WINDOW_PRESENT_GPU
        || input[0] == WINDOW_PRESENT_TRACKED_GPU)
        return -WINDOW_GPU_UNAVAILABLE;
    if (input[0] == WINDOW_PRESENT) return present_window(input, count);
    if (input[0] == WINDOW_PUMP && count == 1) return pump_window();
    if (input[0] == WINDOW_CAPTURE && count == 1) return capture_window(output, capacity);
    if (input[0] == WINDOW_REQUEST_CLOSE && count == 1)
        return PostMessageW(session.window, WM_CLOSE, 0, 0) ? 0 : -IO_ERROR;
    if (input[0] == WINDOW_MINIMIZE && count == 1) { ShowWindow(session.window, SW_MINIMIZE); return 0; }
    if (input[0] == WINDOW_MAXIMIZE && count == 1) { ShowWindow(session.window, SW_MAXIMIZE); return 0; }
    if (input[0] == WINDOW_RESTORE && count == 1) { ShowWindow(session.window, SW_RESTORE); return 0; }
    if (input[0] == WINDOW_STATE && count == 1) {
        if (capacity < 2) return -WINDOW_NO_BUFFER;
        output[0] = !!IsIconic(session.window);
        output[1] = !!IsZoomed(session.window);
        return 2;
    }
    if (input[0] == WINDOW_BEGIN_MOVE && count == 1) return begin_drag(HTCAPTION);
    if (input[0] == WINDOW_BEGIN_RESIZE && count == 2 && input[1] < 8) {
        static const WPARAM edges[] = { HTTOPLEFT, HTTOP, HTTOPRIGHT, HTLEFT,
            HTRIGHT, HTBOTTOMLEFT, HTBOTTOM, HTBOTTOMRIGHT };
        return begin_drag(edges[input[1]]);
    }
    if (input[0] == WINDOW_START_TIMER && count == 5) return start_timer(get_u32(input + 1), output, capacity);
    if (input[0] == WINDOW_CANCEL_TIMER && count == 5) return cancel_timer(get_u32(input + 1));
    if (input[0] == WINDOW_CLIPBOARD_SET) return set_clipboard(input, count);
    if (input[0] == WINDOW_CLIPBOARD_GET && count == 1) return get_clipboard(output, capacity);
    if (input[0] == WINDOW_RESET_IME && count == 1) {
        if (!load_ime()) return -UNSUPPORTED;
        session.high_surrogate = 0;
        reset_ime(&session.ime, session.window);
        return 0;
    }
    if (input[0] == WINDOW_IME_CURSOR) return publish_ime_caret(input, count);
    return -INVALID;
}
