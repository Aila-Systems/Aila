#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <wchar.h>

enum {
    CORE_CELLS = 1048572,
    CORE_PATH = 4096,
    DIRECTORY_BLOCK = 65536,
};

struct directory_reader {
    HANDLE handle;
    unsigned char *records;
    size_t offset;
    uint64_t position;
    bool has_record;
    bool finished;
    struct directory_reader *next;
};

static struct directory_reader *directories;

static int file_error(DWORD code)
{
    switch (code) {
    case ERROR_FILE_NOT_FOUND:
    case ERROR_PATH_NOT_FOUND:
        return -2;
    case ERROR_INVALID_HANDLE:
        return -9;
    case ERROR_NOT_ENOUGH_MEMORY:
    case ERROR_OUTOFMEMORY:
        return -12;
    case ERROR_ACCESS_DENIED:
        return -13;
    case ERROR_DIRECTORY:
        return -20;
    case ERROR_INVALID_PARAMETER:
    case ERROR_INVALID_NAME:
    case ERROR_NO_UNICODE_TRANSLATION:
        return -22;
    case ERROR_FILENAME_EXCED_RANGE:
    case ERROR_INSUFFICIENT_BUFFER:
        return -36;
    default:
        return -5;
    }
}

static int copy_path(const int64_t *core, int64_t position, wchar_t *path)
{
    if (position < 0 || position >= CORE_CELLS)
        return -22;
    char bytes[CORE_PATH];
    size_t count = 0;
    for (; count < CORE_PATH && position + (int64_t)count < CORE_CELLS; count++) {
        const int64_t byte = core[position + (int64_t)count];
        if (byte < 0 || byte > 255)
            return -22;
        bytes[count] = (char)(unsigned char)byte;
        if (byte == 0)
            break;
    }
    if (count == 0)
        return -22;
    if (count == CORE_PATH || position + (int64_t)count == CORE_CELLS)
        return -36;
    const char *input = bytes;
    if (count >= 4 && bytes[0] == '/' && bytes[2] == ':' && bytes[3] == '/')
        input++;
    if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, input, -1, path, CORE_PATH) == 0)
        return file_error(GetLastError());
    return 0;
}

// Directory traversal must distinguish ordinary entries from reparse points.
// Target extraction for reparse points is a separate service.
static int probe_link(int64_t position, const int64_t *core)
{
    wchar_t path[CORE_PATH];
    const int copied = copy_path(core, position, path);
    if (copied < 0)
        return copied;
    const DWORD attributes = GetFileAttributesW(path);
    if (attributes == INVALID_FILE_ATTRIBUTES)
        return file_error(GetLastError());
    return attributes & FILE_ATTRIBUTE_REPARSE_POINT ? -95 : -22;
}

static struct directory_reader *find_directory(HANDLE handle)
{
    for (struct directory_reader *reader = directories; reader != NULL; reader = reader->next) {
        if (reader->handle == handle)
            return reader;
    }
    return NULL;
}

static int open_directory_reader(HANDLE handle, struct directory_reader **result)
{
    struct directory_reader *reader = find_directory(handle);
    if (reader == NULL) {
        reader = calloc(1, sizeof(*reader));
        if (reader == NULL)
            return -12;
        reader->records = malloc(DIRECTORY_BLOCK);
        if (reader->records == NULL) {
            free(reader);
            return -12;
        }
        reader->handle = handle;
        reader->next = directories;
        directories = reader;
    }
    *result = reader;
    return 0;
}

static int release_directory(int64_t fd)
{
    if (fd <= 0)
        return 0;
    struct directory_reader **link = &directories;
    while (*link != NULL && (*link)->handle != (HANDLE)(intptr_t)fd)
        link = &(*link)->next;
    if (*link != NULL) {
        struct directory_reader *reader = *link;
        *link = reader->next;
        free(reader->records);
        free(reader);
    }
    return 0;
}

static int load_directory_block(struct directory_reader *reader)
{
    if (reader->finished)
        return 0;
    if (!GetFileInformationByHandleEx(reader->handle, FileIdBothDirectoryInfo,
                                      reader->records, DIRECTORY_BLOCK)) {
        const DWORD error = GetLastError();
        if (error != ERROR_NO_MORE_FILES)
            return file_error(error);
        reader->finished = true;
        return 0;
    }
    reader->offset = 0;
    reader->has_record = true;
    return 1;
}

static void directory_u64(int64_t *target, uint64_t value)
{
    for (unsigned byte = 0; byte < 8; byte++)
        target[byte] = (value >> (byte * 8)) & 255;
}

static int64_t read_directory(const int64_t *args, int64_t *core)
{
    const int64_t address = args[1];
    const int64_t capacity = args[2];
    if (args[0] <= 0)
        return -9;
    if (address < 0 || address > CORE_CELLS || capacity < 0 || capacity > CORE_PATH
        || capacity > CORE_CELLS - address)
        return -22;
    struct directory_reader *reader;
    const int opened = open_directory_reader((HANDLE)(intptr_t)args[0], &reader);
    if (opened < 0)
        return opened;

    size_t used = 0;
    while (true) {
        if (!reader->has_record) {
            const int loaded = load_directory_block(reader);
            if (loaded <= 0)
                return loaded < 0 && used == 0 ? loaded : (int64_t)used;
        }
        const size_t header = offsetof(FILE_ID_BOTH_DIR_INFO, FileName);
        const size_t remaining = DIRECTORY_BLOCK - reader->offset;
        if (remaining < header)
            return -74;
        const FILE_ID_BOTH_DIR_INFO *entry = (const void *)(reader->records + reader->offset);
        if (entry->FileNameLength == 0 || entry->FileNameLength > remaining - header
            || entry->FileNameLength % sizeof(wchar_t) != 0)
            return -74;
        char name[CORE_PATH];
        const int count = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, entry->FileName,
                                             (int)(entry->FileNameLength / sizeof(wchar_t)),
                                             name, sizeof(name), NULL, NULL);
        if (count <= 0)
            return file_error(GetLastError());
        const size_t record_size = (19 + (size_t)count + 1 + 7) / 8 * 8;
        if (record_size > (size_t)capacity - used)
            return used == 0 ? -22 : (int64_t)used;

        int64_t *target = core + address + used;
        directory_u64(target, (uint64_t)entry->FileId.QuadPart);
        directory_u64(target + 8, ++reader->position);
        target[16] = record_size & 255;
        target[17] = record_size >> 8;
        if (entry->FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT)
            target[18] = 10; // DT_LNK
        else
            target[18] = entry->FileAttributes & FILE_ATTRIBUTE_DIRECTORY ? 4 : 8;
        for (int index = 0; index < count; index++)
            target[19 + index] = (unsigned char)name[index];
        for (size_t index = 19 + (size_t)count; index < record_size; index++)
            target[index] = 0;
        used += record_size;

        const DWORD next = entry->NextEntryOffset;
        if (next == 0) {
            reader->has_record = false;
        } else {
            if (next < header + entry->FileNameLength || next >= remaining || next % 8 != 0)
                return -74;
            reader->offset += next;
        }
    }
}

static int64_t lock_directory(int64_t fd)
{
    if (fd <= 0)
        return -9;
    BY_HANDLE_FILE_INFORMATION info;
    if (!GetFileInformationByHandle((HANDLE)(intptr_t)fd, &info))
        return file_error(GetLastError());
    if (!(info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY))
        return -20;
    wchar_t name[80];
    if (swprintf(name, sizeof(name) / sizeof(*name), L"Global\\AILang-package-%08lx-%08lx%08lx",
                 (unsigned long)info.dwVolumeSerialNumber, (unsigned long)info.nFileIndexHigh,
                 (unsigned long)info.nFileIndexLow) < 0)
        return -5;
    HANDLE mutex = CreateMutexW(NULL, FALSE, name);
    if (mutex == NULL)
        return file_error(GetLastError());
    const DWORD status = WaitForSingleObject(mutex, INFINITE);
    if (status == WAIT_OBJECT_0 || status == WAIT_ABANDONED)
        return (intptr_t)mutex;
    const int error = file_error(GetLastError());
    CloseHandle(mutex);
    return error;
}

static int unlock_directory(int64_t token)
{
    if (token <= 0)
        return -9;
    HANDLE mutex = (HANDLE)(intptr_t)token;
    const int released = ReleaseMutex(mutex) ? 0 : file_error(GetLastError());
    const int closed = CloseHandle(mutex) ? 0 : file_error(GetLastError());
    return released < 0 ? released : closed;
}

int64_t ailang_windows_fs(int64_t operation, const int64_t *args, int64_t *core)
{
    switch (operation) {
    case 40:
        return probe_link(args[0], core);
    case 45:
        return read_directory(args, core);
    case 104:
        return lock_directory(args[0]);
    case 105:
        return unlock_directory(args[0]);
    case 106:
        return release_directory(args[0]);
    default:
        return -38;
    }
}
