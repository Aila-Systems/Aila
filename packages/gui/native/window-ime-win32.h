#ifndef AILA_GUI_WINDOW_IME_WIN32_H
#define AILA_GUI_WINDOW_IME_WIN32_H

#include <imm.h>
#include <wchar.h>
#include "window-wire.h"

typedef struct {
    HIMC (WINAPI *get_context)(HWND);
    BOOL (WINAPI *release_context)(HWND, HIMC);
    LONG (WINAPI *get_string)(HIMC, DWORD, LPVOID, DWORD);
    BOOL (WINAPI *notify)(HIMC, DWORD, DWORD, DWORD);
    BOOL (WINAPI *place_composition)(HIMC, LPCOMPOSITIONFORM);
    BOOL (WINAPI *place_candidate)(HIMC, LPCANDIDATEFORM);
} Win32ImeApi;

typedef struct {
    RECT caret;
    int focused;
    int caret_managed;
    int caret_visible;
    int composing;
    int preediting;
    int resetting;
    int discard_updates;
} Win32Ime;

static Win32ImeApi ime_api;

static int load_ime(void)
{
    if (ime_api.get_context) return 1;
    const HMODULE library = LoadLibraryExW(L"imm32.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!library) return 0;
    Win32ImeApi next;
#define LOAD_IME(field, name) do { \
    const FARPROC symbol = GetProcAddress(library, name); \
    if (!symbol) { FreeLibrary(library); return 0; } \
    memcpy(&next.field, &symbol, sizeof(next.field)); \
} while (0)
    LOAD_IME(get_context, "ImmGetContext");
    LOAD_IME(release_context, "ImmReleaseContext");
    LOAD_IME(get_string, "ImmGetCompositionStringW");
    LOAD_IME(notify, "ImmNotifyIME");
    LOAD_IME(place_composition, "ImmSetCompositionWindow");
    LOAD_IME(place_candidate, "ImmSetCandidateWindow");
#undef LOAD_IME
    ime_api = next;
    return 1;
}

static int ime_accepts_text(const Win32Ime *ime)
{
    return ime->focused && !ime->resetting && (!ime->caret_managed || ime->caret_visible);
}

static void reset_ime(Win32Ime *ime, HWND window)
{
    if (ime->resetting) return;
    if (ime->composing) ime->discard_updates = 1;
    ime->composing = 0;
    ime->preediting = 0;
    ime->resetting = 1;
    const HIMC context = ime_api.get_context(window);
    if (context) {
        ime_api.notify(context, NI_COMPOSITIONSTR, CPS_CANCEL, 0);
        ime_api.release_context(window, context);
    }
    ime->resetting = 0;
}

static void place_ime(const Win32Ime *ime, HWND window, DWORD candidates)
{
    if (!ime->focused || !ime->caret_visible) return;
    const HIMC context = ime_api.get_context(window);
    if (!context) return;
    const POINT below = { ime->caret.left, ime->caret.bottom };
    COMPOSITIONFORM composition = { .dwStyle = CFS_POINT, .ptCurrentPos = below };
    CANDIDATEFORM candidate = { .dwStyle = CFS_EXCLUDE, .ptCurrentPos = below, .rcArea = ime->caret };
    ime_api.place_composition(context, &composition);
    /* IMM exposes up to four candidate lists in the notification bitmask. */
    for (DWORD index = 0; index < 4; ++index) {
        if (!(candidates & (1u << index))) continue;
        candidate.dwIndex = index;
        ime_api.place_candidate(context, &candidate);
    }
    ime_api.release_context(window, context);
}

static void set_ime_caret(Win32Ime *ime, HWND window, RECT caret)
{
    if (ime->caret_managed && EqualRect(&ime->caret, &caret)) return;
    const int visible = caret.right > caret.left && caret.bottom > caret.top;
    if (!ime->caret_managed || (ime->caret_visible && !visible)) reset_ime(ime, window);
    ime->caret_managed = 1;
    ime->caret_visible = visible;
    ime->caret = caret;
    place_ime(ime, window, 1);
}

static void begin_ime(Win32Ime *ime, HWND window)
{
    if (!ime_accepts_text(ime)) return;
    ime->discard_updates = 0;
    ime->composing = 1;
    place_ime(ime, window, 1);
}

// IMM indexes UTF-16 units. The Aila event carries a Unicode scalar offset.
static uint32_t ime_scalar_offset(const wchar_t *text, int length, LONG cursor)
{
    if (cursor < 0 || cursor > length) cursor = length;
    uint32_t offset = 0;
    int unit = 0;
    while (unit < cursor) {
        const wchar_t value = text[unit];
        const int span = value >= 0xd800 && value <= 0xdbff ? 2 : 1;
        if (unit + span > cursor) break;
        unit += span;
        ++offset;
    }
    return offset;
}

// Return zero for unavailable or invalid data, and -1 for a packet overflow.
static int read_ime_event(HIMC context, DWORD field, WindowEvent *event)
{
    wchar_t text[sizeof event->text];
    const LONG bytes = ime_api.get_string(context, field, NULL, 0);
    if (bytes < 0 || bytes % sizeof(wchar_t) != 0) return 0;
    if ((size_t)bytes > sizeof text) return -1;
    if (bytes && ime_api.get_string(context, field, text, (DWORD)bytes) != bytes) return 0;
    const int length = bytes / sizeof(wchar_t);
    if (length && wmemchr(text, 0, (size_t)length)) return 0;
    if (length) {
        const int needed = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, text,
            length, NULL, 0, NULL, NULL);
        if (!needed) return 0;
        if ((size_t)needed >= sizeof event->text) return -1;
        if (WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, text, length,
            event->text, needed, NULL, NULL) != needed) return 0;
    }
    if (field == GCS_COMPSTR) {
        const LONG cursor = ime_api.get_string(context, GCS_CURSORPOS, NULL, 0);
        event->detail = ime_scalar_offset(text, length, cursor);
    }
    return 1;
}

static void end_ime(Win32Ime *ime, void (*emit)(WindowEvent))
{
    ime->composing = 0;
    if (!ime->preediting) return;
    ime->preediting = 0;
    if (!ime->resetting) emit((WindowEvent){ .kind = EVENT_COMPOSITION_ENDED });
}

static void update_ime(Win32Ime *ime, HWND window, LPARAM flags,
    void (*emit)(WindowEvent), int *overflow)
{
    if (!ime_accepts_text(ime) || ime->discard_updates) return;
    if (!flags) { end_ime(ime, emit); return; }
    const HIMC context = ime_api.get_context(window);
    if (!context) return;
    if (flags & GCS_RESULTSTR) {
        WindowEvent event = { .kind = EVENT_TEXT_COMMITTED };
        const int read = read_ime_event(context, GCS_RESULTSTR, &event);
        if (read < 0) *overflow = 1;
        if (read > 0 && event.text[0]) emit(event);
        end_ime(ime, emit);
    }
    if (flags & (GCS_COMPSTR | GCS_CURSORPOS)) {
        WindowEvent event = { .kind = EVENT_COMPOSITION_CHANGED };
        const int read = read_ime_event(context, GCS_COMPSTR, &event);
        if (read < 0) *overflow = 1;
        if (read > 0) { ime->composing = 1; ime->preediting = 1; emit(event); }
    }
    ime_api.release_context(window, context);
}

#endif
