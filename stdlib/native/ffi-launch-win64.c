#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>

enum { FOOTER_SIZE = 64, MAX_COMMAND = 32767 };
static const char footer_magic[] = "AILB1\n";

int64_t aila_execute_windows_image(const wchar_t *executable, wchar_t *line);

static bool read_footer(const wchar_t *image, char footer[FOOTER_SIZE])
{
    HANDLE file = CreateFileW(image, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE,
                              NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE)
        return false;
    LARGE_INTEGER offset;
    offset.QuadPart = -FOOTER_SIZE;
    DWORD count = 0;
    const BOOL read = SetFilePointerEx(file, offset, NULL, FILE_END)
        && ReadFile(file, footer, FOOTER_SIZE, &count, NULL);
    CloseHandle(file);
    return read && count == FOOTER_SIZE;
}

static const char *after_digits(const char *text)
{
    const char *first = text;
    while (*text >= '0' && *text <= '9')
        text++;
    return text == first ? NULL : text;
}

static const char *bundle_relative_path(const char footer[FOOTER_SIZE])
{
    const size_t magic_size = sizeof(footer_magic) - 1;
    if (memcmp(footer, footer_magic, magic_size) != 0)
        return NULL;
    const char *path = footer + magic_size;
    if (memchr(path, '\0', FOOTER_SIZE - magic_size) == NULL ||
        strncmp(path, ".aila-", sizeof(".aila-") - 1) != 0)
        return NULL;
    const char *end = after_digits(path + 8);
    if (end == NULL || *end != '-')
        return NULL;
    end = after_digits(end + 1);
    return end != NULL && strcmp(end, "/program.exe") == 0 ? path : NULL;
}

static const wchar_t *argument_tail(void)
{
    const wchar_t *text = GetCommandLineW();
    bool quoted = false;
    while (*text != L'\0') {
        if (*text == L'"')
            quoted = !quoted;
        if (!quoted && (*text == L' ' || *text == L'\t'))
            break;
        text++;
    }
    return text;
}

static int launch_error(const char *message)
{
    fputs(message, stderr);
    fputc('\n', stderr);
    return 2;
}

int main(void)
{
    static wchar_t image[MAX_COMMAND];
    static wchar_t command[MAX_COMMAND];
    const DWORD size = GetModuleFileNameW(NULL, image, MAX_COMMAND);
    char footer[FOOTER_SIZE];
    if (size == 0 || size >= MAX_COMMAND || !read_footer(image, footer))
        return launch_error("cannot read the Aila FFI bundle launcher");
    const char *relative = bundle_relative_path(footer);
    wchar_t *leaf = wcsrchr(image, L'\\');
    if (relative == NULL || leaf == NULL || (size_t)(leaf + 1 - image) + strlen(relative) >= MAX_COMMAND)
        return launch_error("invalid Aila FFI bundle path");
    leaf++;
    for (; *relative != '\0'; relative++)
        *leaf++ = *relative == '/' ? L'\\' : (unsigned char)*relative;
    *leaf = L'\0';
    if (swprintf(command, MAX_COMMAND, L"\"%ls\"%ls", image, argument_tail()) < 0)
        return launch_error("Aila FFI launch arguments exceed the Windows limit");
    const int64_t result = aila_execute_windows_image(image, command);
    if (result < 0)
        return launch_error("cannot start the published Aila FFI bundle");
    ExitProcess((DWORD)result);
}
