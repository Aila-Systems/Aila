#ifndef AILA_GUI_FONT_PLATFORM_H
#define AILA_GUI_FONT_PLATFORM_H

#include <stdint.h>
#include <string.h>

enum { FONT_PATH_LIMIT = 4096 };

typedef struct {
    uint64_t device;
    uint64_t file;
    uint64_t size;
    uint64_t modified;
    uint64_t modified_nanoseconds;
    uint64_t changed;
    uint64_t changed_nanoseconds;
} FontFileIdentity;

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0a00
#endif
#include <windows.h>
#include <wchar.h>

// The Aila build bundle places the font provider and its DLLs beside program.exe.
// Use the full path and resolve transitive dependencies in that same directory.
static HMODULE open_font_library(const wchar_t *name)
{
    wchar_t path[32768];
    const DWORD capacity = sizeof path / sizeof path[0];
    const DWORD length = GetModuleFileNameW(NULL, path, capacity);
    if (!length || length >= capacity) return NULL;
    wchar_t *separator = wcsrchr(path, L'\\');
    if (!separator) return NULL;
    const size_t base = (size_t)(separator + 1 - path);
    const size_t count = wcslen(name) + 1;
    if (count > capacity - base) return NULL;
    memcpy(path + base, name, count * sizeof path[0]);
    return LoadLibraryExW(path, NULL, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
}

static void *open_fontconfig(void) { return open_font_library(L"libfontconfig-1.dll"); }
static void *open_harfbuzz(void) { return open_font_library(L"libharfbuzz-0.dll"); }
static void *font_library_symbol(void *library, const char *name)
{
    return (void *)GetProcAddress((HMODULE)library, name);
}

static int read_font_identity(const char *path, FontFileIdentity *identity)
{
    wchar_t wide[FONT_PATH_LIMIT];
    if (!MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, path, -1, wide, FONT_PATH_LIMIT)) return 0;
    HANDLE file = CreateFileW(wide, FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return 0;
    BY_HANDLE_FILE_INFORMATION info;
    FILE_BASIC_INFO basic;
    const BOOL found = GetFileInformationByHandle(file, &info)
        && GetFileInformationByHandleEx(file, FileBasicInfo, &basic, sizeof basic);
    CloseHandle(file);
    if (!found) return 0;
    const uint64_t modified = (uint64_t)basic.LastWriteTime.QuadPart;
    const uint64_t changed = (uint64_t)basic.ChangeTime.QuadPart;
    const uint64_t ticks_per_second = 10000000;
    *identity = (FontFileIdentity){
        .device = info.dwVolumeSerialNumber,
        .file = (uint64_t)info.nFileIndexHigh << 32 | info.nFileIndexLow,
        .size = (uint64_t)info.nFileSizeHigh << 32 | info.nFileSizeLow,
        .modified = modified / ticks_per_second,
        .modified_nanoseconds = (modified % ticks_per_second) * 100,
        .changed = changed / ticks_per_second,
        .changed_nanoseconds = (changed % ticks_per_second) * 100
    };
    return 1;
}

#else
#include <dlfcn.h>
#include <sys/stat.h>

static void *open_fontconfig(void) { return dlopen("libfontconfig.so.1", RTLD_NOW | RTLD_LOCAL); }
static void *open_harfbuzz(void) { return dlopen("libharfbuzz.so.0", RTLD_NOW | RTLD_LOCAL); }
static void *font_library_symbol(void *library, const char *name) { return dlsym(library, name); }

static int read_font_identity(const char *path, FontFileIdentity *identity)
{
    struct stat status;
    if (stat(path, &status) != 0) return 0;
    *identity = (FontFileIdentity){
        .device = status.st_dev,
        .file = status.st_ino,
        .size = status.st_size,
        .modified = status.st_mtime,
        .changed = status.st_ctime,
#if defined(__APPLE__)
        .modified_nanoseconds = status.st_mtimespec.tv_nsec,
        .changed_nanoseconds = status.st_ctimespec.tv_nsec
#elif defined(__linux__) || defined(__FreeBSD__)
        .modified_nanoseconds = status.st_mtim.tv_nsec,
        .changed_nanoseconds = status.st_ctim.tv_nsec
#endif
    };
    return 1;
}
#endif

#endif
