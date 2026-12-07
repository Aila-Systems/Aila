#include "../../../packages/gui/native/pixel-window-win32.c"

/* Feed deterministic IMM data through the real Win32 window procedure. */
static const wchar_t *composition;
static const wchar_t *result;
static LONG cursor;
static int contexts_opened, contexts_released, cancellations;
static CANDIDATEFORM candidate;
static COMPOSITIONFORM position;

static void check(int condition, const char *message)
{
    if (!condition) { fprintf(stderr, "Win32 IME: %s\n", message); exit(1); }
}

static HIMC WINAPI test_get_context(HWND window)
{
    ++contexts_opened;
    return (HIMC)window;
}

static BOOL WINAPI test_release_context(HWND window, HIMC context)
{
    ++contexts_released;
    return (HIMC)window == context;
}

static LONG WINAPI test_string(HIMC context, DWORD field, LPVOID output, DWORD capacity)
{
    (void)context;
    if (field == GCS_CURSORPOS) return cursor;
    const wchar_t *text = field == GCS_COMPSTR ? composition : result;
    if (!text) return IMM_ERROR_NODATA;
    const DWORD size = (DWORD)(wcslen(text) * sizeof(*text));
    if (!capacity) return (LONG)size;
    check(capacity >= size, "composition buffer size");
    memcpy(output, text, size);
    return (LONG)size;
}

static BOOL WINAPI test_notify(HIMC context, DWORD action, DWORD index, DWORD value)
{
    check(action == NI_COMPOSITIONSTR && index == CPS_CANCEL && !value, "native cancellation request");
    ++cancellations;
    SendMessageW((HWND)context, WM_IME_COMPOSITION, 0, GCS_RESULTSTR);
    SendMessageW((HWND)context, WM_CHAR, L'z', 0);
    SendMessageW((HWND)context, WM_IME_ENDCOMPOSITION, 0, 0);
    return TRUE;
}

static BOOL WINAPI test_composition_window(HIMC context, LPCOMPOSITIONFORM form)
{
    (void)context;
    position = *form;
    return TRUE;
}

static BOOL WINAPI test_candidate_window(HIMC context, LPCANDIDATEFORM form)
{
    (void)context;
    candidate = *form;
    return TRUE;
}

static void expect_event(uint8_t kind, uint32_t detail, const char *text, int handled)
{
    const uint8_t input[] = { WINDOW_NEXT };
    uint8_t output[8192];
    check(session.events.length > 0, "missing event");
    const int64_t size = aila_bytes_v1(input, sizeof input, output, sizeof output);
    enum { HEADER_SIZE = 45, X_OFFSET = 13, DETAIL_OFFSET = 33, KEY_LENGTH_OFFSET = 41 };
    check(size >= HEADER_SIZE && output[0] == kind, "event kind");
    check(get_u32(output + DETAIL_OFFSET) == detail, "scalar cursor or event detail");
    check(get_u32(output + X_OFFSET) == (uint32_t)handled, "IME key status");
    const uint16_t key_length = get_u16(output + KEY_LENGTH_OFFSET);
    const uint16_t text_length = get_u16(output + KEY_LENGTH_OFFSET + 2);
    check(size == HEADER_SIZE + (int)key_length + (int)text_length && text_length == strlen(text)
        && !memcmp(output + HEADER_SIZE + key_length, text, text_length), "UTF-8 contents");
}

int main(void)
{
    ime_api = (Win32ImeApi){ test_get_context, test_release_context, test_string, test_notify,
        test_composition_window, test_candidate_window };
    const uint8_t open[] = { WINDOW_OPEN, 160, 0, 0, 0, 120, 0, 0, 0, 3, 0, 2, 0, 3, 0, 'I', 'M', 'E' };
    const uint8_t caret[] = { WINDOW_IME_CURSOR, 42, 0, 57, 0, 4, 0, 18, 0 };
    const uint8_t hidden[] = { WINDOW_IME_CURSOR, 0, 0, 0, 0, 0, 0, 0, 0 };
    const uint8_t outside[] = { WINDOW_IME_CURSOR, 240, 0, 57, 0, 4, 0, 18, 0 };
    const uint8_t reset[] = { WINDOW_RESET_IME };
    const uint8_t close[] = { WINDOW_CLOSE };
    uint8_t reply[8];
    check(aila_bytes_v1(open, sizeof open, reply, sizeof reply) == sizeof reply, "open probe window");
    const HWND window = session.window;
    SendMessageW(window, WM_SETFOCUS, 0, 0);
    memset(&session.events, 0, sizeof session.events);
    check(aila_bytes_v1(caret, sizeof caret, NULL, 0) == 0, "publish caret");
    check(position.dwStyle == CFS_POINT && position.ptCurrentPos.x == 42 && position.ptCurrentPos.y == 75,
        "composition position below physical caret");
    check(candidate.dwStyle == CFS_EXCLUDE && candidate.ptCurrentPos.x == 42
        && candidate.rcArea.top == 57 && candidate.rcArea.right == 46 && candidate.rcArea.bottom == 75,
        "candidate exclusion area");
    SendMessageW(window, WM_IME_NOTIFY, IMN_OPENCANDIDATE, 1u << 2);
    check(candidate.dwIndex == 2 && candidate.rcArea.left == 42, "placement for a newly opened candidate list");
    check(aila_bytes_v1(outside, sizeof outside, NULL, 0) == -INVALID, "reject caret outside canvas");

    SendMessageW(window, WM_IME_STARTCOMPOSITION, 0, 0);
    composition = L"A\U0001f603\u0431";
    cursor = 3;
    SendMessageW(window, WM_IME_COMPOSITION, 0, GCS_COMPSTR | GCS_CURSORPOS);
    const char *preedit = "A\xf0\x9f\x98\x83\xd0\xb1";
    expect_event(EVENT_COMPOSITION_CHANGED, 2, preedit, 0);
    cursor = 2;
    SendMessageW(window, WM_IME_COMPOSITION, 0, GCS_CURSORPOS);
    expect_event(EVENT_COMPOSITION_CHANGED, 1, preedit, 0);
    SendMessageW(window, WM_KEYDOWN, VK_PROCESSKEY, 0);
    expect_event(EVENT_KEY_DOWN, 0, "", 1);

    result = L"\u4e16";
    composition = L"\u306a";
    cursor = 1;
    SendMessageW(window, WM_IME_COMPOSITION, 0, GCS_RESULTSTR | GCS_COMPSTR);
    expect_event(EVENT_TEXT_COMMITTED, 0, "\xe4\xb8\x96", 0);
    expect_event(EVENT_COMPOSITION_ENDED, 0, "", 0);
    expect_event(EVENT_COMPOSITION_CHANGED, 1, "\xe3\x81\xaa", 0);
    SendMessageW(window, WM_IME_CHAR, 0x4e16, 0);
    check(session.events.length == 0, "no duplicate native commit");

    const int before = cancellations;
    check(aila_bytes_v1(reset, sizeof reset, NULL, 0) == 0 && cancellations == before + 1, "reset composition");
    SendMessageW(window, WM_IME_COMPOSITION, 0, GCS_RESULTSTR);
    check(session.events.length == 0, "discard synchronous and late updates from canceled composition");

    SendMessageW(window, WM_IME_STARTCOMPOSITION, 0, 0);
    composition = L"";
    SendMessageW(window, WM_IME_COMPOSITION, 0, GCS_COMPSTR);
    expect_event(EVENT_COMPOSITION_CHANGED, 0, "", 0);
    SendMessageW(window, WM_IME_ENDCOMPOSITION, 0, 0);
    expect_event(EVENT_COMPOSITION_ENDED, 0, "", 0);
    SendMessageW(window, WM_IME_COMPOSITION, 0, GCS_RESULTSTR);
    expect_event(EVENT_TEXT_COMMITTED, 0, "\xe4\xb8\x96", 0);
    check(aila_bytes_v1(hidden, sizeof hidden, NULL, 0) == 0, "hide caret");
    SendMessageW(window, WM_IME_COMPOSITION, 0, GCS_RESULTSTR);
    check(session.events.length == 0, "composition disabled after leaving text field");
    SendMessageW(window, WM_CHAR, L'a', 0);
    expect_event(EVENT_TEXT_COMMITTED, 0, "a", 0);

    check(aila_bytes_v1(caret, sizeof caret, NULL, 0) == 0, "restore text focus");
    SendMessageW(window, WM_IME_STARTCOMPOSITION, 0, 0);
    wchar_t many[1500];
    for (size_t n = 0; n + 1 < sizeof many / sizeof many[0]; ++n) many[n] = L'\u3042';
    many[sizeof many / sizeof many[0] - 1] = 0;
    composition = many;
    SendMessageW(window, WM_IME_COMPOSITION, 0, GCS_COMPSTR);
    uint8_t output[8192];
    const uint8_t next[] = { WINDOW_NEXT };
    check(aila_bytes_v1(next, sizeof next, output, sizeof output) == -WINDOW_NO_BUFFER, "oversize UTF-8 rejected");
    composition = L"a";
    SendMessageW(window, WM_IME_COMPOSITION, 0, GCS_COMPSTR);
    expect_event(EVENT_COMPOSITION_CHANGED, 1, "a", 0);
    SendMessageW(window, WM_KILLFOCUS, 0, 0);
    expect_event(EVENT_FOCUS_LEFT, 0, "", 0);
    SendMessageW(window, WM_IME_COMPOSITION, 0, GCS_RESULTSTR);
    check(session.events.length == 0, "focus loss discards the old composition");
    SendMessageW(window, WM_IME_STARTCOMPOSITION, 0, 0);
    SendMessageW(window, WM_IME_COMPOSITION, 0, GCS_COMPSTR);
    check(session.events.length == 0, "ignore preedit until focus returns");
    check(contexts_opened == contexts_released, "release every acquired context");
    check(aila_bytes_v1(close, sizeof close, NULL, 0) == 0, "close probe window");
    puts("PASS Win32 IME messages, Unicode scalar cursor, cancellation and candidate positioning with a test provider");
    return 0;
}
