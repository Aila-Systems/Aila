#if defined(__APPLE__)
#define _DARWIN_C_SOURCE
#else
#define _GNU_SOURCE
#endif

#include <errno.h>
#include <ffi.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ffi-abi.h"

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#define AILA_FFI_EXPORT __declspec(dllexport)
int64_t aila_windows_process(int64_t operation, const int64_t *args, int64_t *core);
int64_t aila_windows_fs(int64_t operation, const int64_t *args, int64_t *core);
#else
#include <dlfcn.h>
#if defined(__APPLE__)
#include <sys/stat.h>
#include "darwin-path.h"
#else
#include <link.h>
#endif
#define AILA_FFI_EXPORT __attribute__((visibility("default")))
#endif

// These errors are part of the Aila bridge ABI. The values in errno.h vary
// with the C runtime that builds the bridge.
#define AILA_ENAMETOOLONG 36
#define AILA_ENOSYS 38
#define AILA_EOVERFLOW 75

enum {
    CORE_CELLS = 1048572,
    STRING_BYTES = 4096,
    MAX_ARGUMENTS = 16,
    MAX_LIBRARIES = 64,
    MAX_SYMBOLS = 1024,
    MAX_BUFFERS = 64,
    MAX_BUFFER_BYTES = 1048576,
};

enum value_type {
    VALUE_VOID, I32, U32, I64, U64, POINTER, F32, F64, CSTRING, I8, U8, I16, U16,
};

struct library {
    int64_t id;
    void *handle;
};

struct symbol {
    int64_t id;
    int64_t library_id;
    void *address;
};

struct buffer {
    unsigned char *bytes;
    size_t size;
};

union value {
    ffi_arg word;
    int64_t i64;
    uint64_t u64;
    int32_t i32;
    uint32_t u32;
    int16_t i16;
    uint16_t u16;
    int8_t i8;
    uint8_t u8;
    void *pointer;
    float f32;
    double f64;
};

static struct library libraries[MAX_LIBRARIES];
static struct symbol symbols[MAX_SYMBOLS];
static struct buffer buffers[MAX_BUFFERS];
static int64_t next_id = 1;
static char last_error[1024];

static bool core_span(int64_t start, int64_t count)
{
    return start >= 0 && start <= CORE_CELLS && count >= 0 && count <= CORE_CELLS - start;
}

static int copy_string(const int64_t *core, int64_t start, char text[STRING_BYTES])
{
    if (!core_span(start, 1))
        return -EINVAL;
    for (int64_t index = 0; index < STRING_BYTES && index < CORE_CELLS - start; index++) {
        int64_t byte = core[start + index];
        if (byte < 0 || byte > UINT8_MAX)
            return -EINVAL;
        text[index] = (char)byte;
        if (byte == 0)
            return 0;
    }
    return -AILA_ENAMETOOLONG;
}

static int64_t loader_error(const char *message, int error)
{
    snprintf(last_error, sizeof(last_error), "%s", message == NULL ? "dynamic loader error" : message);
    return -error;
}

static const char *last_loader_error(void)
{
#ifdef _WIN32
    static char message[64];
    snprintf(message, sizeof(message), "Windows loader error %lu", (unsigned long)GetLastError());
    return message;
#else
    return dlerror();
#endif
}

#if defined(__APPLE__)
static const char *darwin_loader_path(const char *name, char path[STRING_BYTES])
{
    if (strncmp(name, "$ORIGIN/", 8) != 0)
        return name;
    if (aila_darwin_executable(path, STRING_BYTES) < 0)
        return NULL;
    char *leaf = strrchr(path, '/');
    const size_t size = strlen(name + 8) + 1;
    if (leaf == NULL || (size_t)(leaf + 1 - path) + size > STRING_BYTES)
        return NULL;
    memcpy(leaf + 1, name + 8, size);
    return path;
}
#endif

static void *loader_open(const char *name, bool exact)
{
#ifdef _WIN32
    (void)exact;
    wchar_t wide[STRING_BYTES];
    DWORD prefix = 0;
    bool origin = strncmp(name, "$ORIGIN/", 8) == 0;
    if (origin) {
        prefix = GetModuleFileNameW(NULL, wide, STRING_BYTES);
        if (prefix == 0 || prefix >= STRING_BYTES)
            return NULL;
        while (prefix > 0 && wide[prefix - 1] != L'\\' && wide[prefix - 1] != L'/')
            prefix--;
        if (prefix == 0) {
            SetLastError(ERROR_INVALID_NAME);
            return NULL;
        }
        name += 8;
    }
    if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, name, -1,
                            wide + prefix, (int)(STRING_BYTES - prefix)) == 0)
        return NULL;
    if (origin)
        return LoadLibraryExW(wide, NULL, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
    return LoadLibraryW(wide);
#elif defined(__APPLE__)
    char path[STRING_BYTES];
    name = darwin_loader_path(name, path);
    if (name == NULL)
        return NULL;
    return dlopen(name, RTLD_NOW | RTLD_LOCAL | (exact ? RTLD_FIRST : 0));
#else
    (void)exact;
    return dlopen(name, RTLD_NOW | RTLD_LOCAL);
#endif
}

static void *loader_symbol(void *handle, const char *name, const char **failure)
{
#ifdef _WIN32
    void *address = (void *)GetProcAddress(handle, name);
    *failure = address == NULL ? last_loader_error() : NULL;
#else
    dlerror();
    void *address = dlsym(handle, name);
    *failure = dlerror();
#endif
    return address;
}

static bool loader_close(void *handle)
{
#ifdef _WIN32
    return FreeLibrary(handle) != 0;
#else
    return dlclose(handle) == 0;
#endif
}

static bool loader_owns_symbol(void *handle, void *address, const char *name)
{
#ifdef _WIN32
    (void)name;
    HMODULE definition = NULL;
    return GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS
               | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT, (LPCWSTR)address, &definition)
        && definition == handle;
#elif defined(__APPLE__)
    (void)handle;
    char path[STRING_BYTES];
    name = darwin_loader_path(name, path);
    Dl_info info;
    struct stat library, definition;
    return name != NULL && dladdr(address, &info) != 0 && info.dli_fname != NULL
        && stat(name, &library) == 0 && stat(info.dli_fname, &definition) == 0
        && library.st_dev == definition.st_dev && library.st_ino == definition.st_ino;
#else
    (void)name;
    struct link_map *library = NULL;
    void *definition = NULL;
    Dl_info info;
    return dlinfo(handle, RTLD_DI_LINKMAP, &library) == 0
        && dladdr1(address, &info, &definition, RTLD_DL_LINKMAP) != 0
        && definition == library;
#endif
}

static struct library *find_library(int64_t id)
{
    for (size_t index = 0; id > 0 && index < MAX_LIBRARIES; index++) {
        if (libraries[index].id == id)
            return &libraries[index];
    }
    return NULL;
}

static struct symbol *find_symbol(int64_t id)
{
    for (size_t index = 0; id > 0 && index < MAX_SYMBOLS; index++) {
        if (symbols[index].id == id)
            return &symbols[index];
    }
    return NULL;
}

static struct buffer *find_buffer(int64_t address)
{
    for (size_t index = 0; address != 0 && index < MAX_BUFFERS; index++) {
        if ((intptr_t)buffers[index].bytes == address)
            return &buffers[index];
    }
    return NULL;
}

static int64_t open_library(const int64_t *core, int64_t start)
{
    char name[STRING_BYTES];
    int copied = copy_string(core, start, name);
    if (copied < 0)
        return copied;
    for (size_t index = 0; index < MAX_LIBRARIES; index++) {
        if (libraries[index].id != 0)
            continue;
        if (next_id == INT64_MAX)
            return -AILA_EOVERFLOW;
        void *handle = loader_open(name, false);
        if (handle == NULL)
            return loader_error(last_loader_error(), ENOENT);
        libraries[index] = (struct library){next_id++, handle};
        return libraries[index].id;
    }
    return -EMFILE;
}

static int64_t lookup_symbol(const int64_t *core, int64_t id, int64_t start)
{
    struct library *library = find_library(id);
    if (library == NULL)
        return -EBADF;
    char name[STRING_BYTES];
    int copied = copy_string(core, start, name);
    if (copied < 0)
        return copied;
    const char *failure;
    void *address = loader_symbol(library->handle, name, &failure);
    if (failure != NULL)
        return loader_error(failure, ENOENT);
    if (address == NULL)
        return -ENOENT;
    struct symbol *available = NULL;
    for (size_t index = 0; index < MAX_SYMBOLS; index++) {
        struct symbol *entry = &symbols[index];
        if (entry->library_id == id && entry->address == address)
            return entry->id;
        if (available == NULL && entry->id == 0)
            available = entry;
    }
    if (available == NULL)
        return -ENOSPC;
    if (next_id == INT64_MAX)
        return -AILA_EOVERFLOW;
    *available = (struct symbol){next_id++, id, address};
    return available->id;
}

static int close_library(int64_t id)
{
    struct library *library = find_library(id);
    if (library == NULL)
        return -EBADF;
    if (!loader_close(library->handle))
        return (int)loader_error(last_loader_error(), EIO);
    *library = (struct library){0};
    for (size_t index = 0; index < MAX_SYMBOLS; index++) {
        if (symbols[index].library_id == id)
            symbols[index] = (struct symbol){0};
    }
    return 0;
}

static ffi_type *c_type(int64_t type)
{
    switch (type) {
    case VALUE_VOID: return &ffi_type_void;
    case I32: return &ffi_type_sint32;
    case U32: return &ffi_type_uint32;
    case I64: return &ffi_type_sint64;
    case U64: return &ffi_type_uint64;
    case POINTER: case CSTRING: return &ffi_type_pointer;
    case F32: return &ffi_type_float;
    case F64: return &ffi_type_double;
    case I8: return &ffi_type_sint8;
    case U8: return &ffi_type_uint8;
    case I16: return &ffi_type_sint16;
    case U16: return &ffi_type_uint16;
    default: return NULL;
    }
}

static int write_argument(union value *target, int64_t type, int64_t raw, const int64_t *core, char *text)
{
    uint32_t bits32 = (uint32_t)raw;
    switch (type) {
    case I32:
        if (raw < INT32_MIN || raw > INT32_MAX) return -ERANGE;
        target->i32 = (int32_t)raw; return 0;
    case U32:
        if (raw < 0 || raw > UINT32_MAX) return -ERANGE;
        target->u32 = bits32; return 0;
    case I64: target->i64 = raw; return 0;
    case U64: target->u64 = (uint64_t)raw; return 0;
    case POINTER: target->pointer = (void *)(uintptr_t)raw; return 0;
    case F32:
        if (raw < 0 || raw > UINT32_MAX) return -ERANGE;
        memcpy(&target->f32, &bits32, sizeof(bits32)); return 0;
    case F64: memcpy(&target->f64, &raw, sizeof(raw)); return 0;
    case I8:
        if (raw < INT8_MIN || raw > INT8_MAX) return -ERANGE;
        target->i8 = (int8_t)raw; return 0;
    case U8:
        if (raw < 0 || raw > UINT8_MAX) return -ERANGE;
        target->u8 = (uint8_t)raw; return 0;
    case I16:
        if (raw < INT16_MIN || raw > INT16_MAX) return -ERANGE;
        target->i16 = (int16_t)raw; return 0;
    case U16:
        if (raw < 0 || raw > UINT16_MAX) return -ERANGE;
        target->u16 = (uint16_t)raw; return 0;
    case CSTRING:
        target->pointer = text;
        return copy_string(core, raw, text);
    default: return -EINVAL;
    }
}

static int64_t read_result(const union value *result, int64_t type)
{
    uint32_t real32;
    int64_t bits;
    switch (type) {
    case I8: return (int8_t)result->word;
    case U8: return (uint8_t)result->word;
    case I16: return (int16_t)result->word;
    case U16: return (uint16_t)result->word;
    case I32: return (int32_t)result->word;
    case U32: return (uint32_t)result->word;
    case I64: return result->i64;
    case U64: memcpy(&bits, &result->u64, sizeof(bits)); return bits;
    case POINTER: return (intptr_t)result->pointer;
    case F32: memcpy(&real32, &result->f32, sizeof(real32)); return real32;
    case F64: memcpy(&bits, &result->f64, sizeof(bits)); return bits;
    default: return 0;
    }
}

static int invoke(int64_t *core, int64_t start)
{
    if (!core_span(start, 4))
        return -EINVAL;
    int64_t *frame = core + start;
    int64_t count = frame[2];
    if (count < 0 || count > MAX_ARGUMENTS || !core_span(start, 4 + 2 * count))
        return -EINVAL;
    const struct symbol *symbol = find_symbol(frame[0]);
    if (symbol == NULL)
        return -EBADF;
    int64_t result_type = frame[1];
    ffi_type *result = c_type(result_type);
    if (result == NULL || result_type == CSTRING)
        return -EINVAL;

    ffi_type *types[MAX_ARGUMENTS];
    void *arguments[MAX_ARGUMENTS];
    union value values[MAX_ARGUMENTS];
    char strings[MAX_ARGUMENTS][STRING_BYTES];
    for (int64_t index = 0; index < count; index++) {
        int64_t type = frame[4 + index * 2];
        types[index] = c_type(type);
        if (types[index] == NULL || type == VALUE_VOID)
            return -EINVAL;
        int status = write_argument(&values[index], type, frame[5 + index * 2], core, strings[index]);
        if (status < 0)
            return status;
        arguments[index] = &values[index];
    }

    ffi_cif call;
    if (ffi_prep_cif(&call, FFI_DEFAULT_ABI, (unsigned int)count, result, types) != FFI_OK)
        return -EINVAL;
    union value returned = {0};
    ffi_call(&call, FFI_FN(symbol->address), &returned, arguments);
    frame[3] = read_result(&returned, result_type);
    return 0;
}

static int64_t allocate_buffer(int64_t size)
{
    if (size < 1 || size > MAX_BUFFER_BYTES)
        return -EINVAL;
    for (size_t index = 0; index < MAX_BUFFERS; index++) {
        if (buffers[index].bytes != NULL)
            continue;
        unsigned char *bytes = calloc((size_t)size, 1);
        if (bytes == NULL)
            return -ENOMEM;
        buffers[index] = (struct buffer){bytes, (size_t)size};
        return (intptr_t)bytes;
    }
    return -ENOSPC;
}

static int release_buffer(int64_t address)
{
    struct buffer *buffer = find_buffer(address);
    if (buffer == NULL)
        return -EBADF;
    free(buffer->bytes);
    *buffer = (struct buffer){0};
    return 0;
}

static int transfer_buffer(int64_t *core, int64_t start, bool into_native)
{
    if (!core_span(start, 4))
        return -EINVAL;
    int64_t offset = core[start + 1];
    int64_t address = core[start + 2];
    int64_t count = core[start + 3];
    const struct buffer *buffer = find_buffer(core[start]);
    if (buffer == NULL)
        return -EBADF;
    if (!core_span(address, count) || offset < 0 || (uint64_t)offset > buffer->size
        || (uint64_t)count > buffer->size - (size_t)offset)
        return -EINVAL;
    unsigned char *bytes = buffer->bytes + offset;
    if (into_native) {
        for (int64_t index = 0; index < count; index++) {
            if (core[address + index] < 0 || core[address + index] > UINT8_MAX)
                return -EINVAL;
        }
        for (int64_t index = 0; index < count; index++)
            bytes[index] = (unsigned char)core[address + index];
    } else {
        for (int64_t index = 0; index < count; index++)
            core[address + index] = bytes[index];
    }
    return 0;
}

static int64_t copy_error(int64_t *core, int64_t start, int64_t capacity)
{
    if (!core_span(start, capacity) || capacity < 1)
        return -EINVAL;
    size_t count = strlen(last_error);
    if ((uint64_t)capacity <= count)
        count = (size_t)capacity - 1;
    for (size_t index = 0; index < count; index++)
        core[start + (int64_t)index] = (unsigned char)last_error[index];
    core[start + (int64_t)count] = 0;
    return (int64_t)count;
}

typedef int64_t (*bytes_transform)(const uint8_t *, size_t, uint8_t *, size_t);

struct bytes_adapter {
    const char *path;
    bytes_transform transform;
    struct bytes_adapter *next;
};

struct bytes_request {
    int64_t *arena;
    int64_t cells;
    int64_t alias;
    int64_t frame;
};

static struct bytes_adapter *byte_adapters;

static bool private_span(const struct bytes_request *request, int64_t start, int64_t count)
{
    return start > 0 && start <= request->cells && count >= 0 && count <= (request->cells - start) / 2;
}

static const char *adapter_path(const struct bytes_request *request, const char *table)
{
    const int64_t alias = request->alias;
    if (alias <= 0 || alias >= request->cells)
        return NULL;
    const int64_t length = request->arena[alias];
    if (!private_span(request, alias + 1, length))
        return NULL;
    while (*table != '\0') {
        const size_t size = strlen(table);
        const char *path = table + size + 1;
        if ((uint64_t)length == size) {
            int64_t index = 0;
            while (index < length && request->arena[alias + 1 + index * 2] == 0
                   && request->arena[alias + 2 + index * 2] == (uint8_t)table[index])
                index++;
            if (index == length)
                return path;
        }
        table = path + strlen(path) + 1;
    }
    return NULL;
}

static int load_bytes_adapter(const char *path, bytes_transform *transform)
{
    for (struct bytes_adapter *item = byte_adapters; item != NULL; item = item->next) {
        if (item->path == path) {
            *transform = item->transform;
            return 0;
        }
    }
    struct bytes_adapter *item = malloc(sizeof(*item));
    if (item == NULL)
        return -ENOMEM;
    void *handle = loader_open(path, true);
    if (handle == NULL) {
        int failure = (int)loader_error(last_loader_error(), ENOENT);
        free(item);
        return failure;
    }
    const char *failure;
    void *address = loader_symbol(handle, "aila_bytes_v1", &failure);
    if (failure != NULL || address == NULL) {
        address = loader_symbol(handle, "ailang_bytes_v1", &failure);
    }
    if (failure != NULL || address == NULL || !loader_owns_symbol(handle, address, path)) {
        loader_close(handle);
        free(item);
        return (int)loader_error("the adapter must export aila_bytes_v1", ENOENT);
    }
    // Keep the approved library loaded so its native state persists between calls.
    *item = (struct bytes_adapter){path, (bytes_transform)address, byte_adapters};
    byte_adapters = item;
    *transform = item->transform;
    return 0;
}

static int64_t transform_bytes(const char *path, const uint8_t *input, size_t count,
                               uint8_t *output, size_t capacity)
{
    bytes_transform transform;
    int64_t result = load_bytes_adapter(path, &transform);
    if (result < 0)
        return result;
    result = transform(input, count, output, capacity);
    if (result >= 0 && (uint64_t)result > capacity)
        return -AILA_EOVERFLOW;
    return result;
}

static int64_t invoke_bytes(const struct bytes_request *request, const char *table)
{
    const int64_t frame = request->frame;
    int64_t *arena = request->arena;
    if (frame <= 0 || frame >= request->cells || !private_span(request, frame + 1, 4)
        || arena[frame] != 4)
        return -EINVAL;
    for (int field = 0; field < 4; field++) {
        if (arena[frame + 1 + field * 2] != 0)
            return -EINVAL;
    }
    const int64_t input_start = arena[frame + 2];
    const int64_t input_size = arena[frame + 4];
    const int64_t output_start = arena[frame + 6];
    const int64_t output_capacity = arena[frame + 8];
    if (!private_span(request, input_start, input_size) || !private_span(request, output_start, output_capacity))
        return -EINVAL;
    const char *path = adapter_path(request, table);
    if (path == NULL)
        return -ENOENT;

    uint8_t *input = malloc(input_size > 0 ? (size_t)input_size : 1);
    uint8_t *output = calloc(output_capacity > 0 ? (size_t)output_capacity : 1, 1);
    int64_t result = -ENOMEM;
    if (input == NULL || output == NULL)
        goto done;
    for (int64_t index = 0; index < input_size; index++) {
        const int64_t pair = input_start + index * 2;
        const int64_t value = arena[pair + 1];
        if (arena[pair] != 0 || value < 0 || value > UINT8_MAX) {
            result = -EINVAL;
            goto done;
        }
        input[index] = (uint8_t)value;
    }
    result = transform_bytes(path, input, (size_t)input_size, output, (size_t)output_capacity);
    for (int64_t index = 0; index < result; index++) {
        const int64_t pair = output_start + index * 2;
        arena[pair] = 0;
        arena[pair + 1] = output[index];
    }

done:
    free(output);
    free(input);
    return result;
}

// Layout shared with ailac/src/runtime/foreign_bytes.aila. The caller has
// already checked these spans against the live packed values.
struct packed_bytes_request {
    const uint8_t *alias;
    size_t alias_size;
    const uint8_t *input;
    size_t input_size;
    uint8_t *output;
    size_t output_capacity;
};

_Static_assert(sizeof(struct packed_bytes_request) == 6 * sizeof(int64_t), "packed byte request uses six native words");

static const char *packed_adapter_path(const struct packed_bytes_request *request, const char *table)
{
    while (*table != '\0') {
        const size_t size = strlen(table);
        const char *path = table + size + 1;
        if (request->alias_size == size && memcmp(request->alias, table, size) == 0)
            return path;
        table = path + strlen(path) + 1;
    }
    return NULL;
}

static int64_t invoke_packed_bytes(const struct packed_bytes_request *request, const char *table)
{
    const char *path = packed_adapter_path(request, table);
    if (path == NULL)
        return -ENOENT;
    uint8_t *input = malloc(request->input_size > 0 ? request->input_size : 1);
    uint8_t *output = calloc(request->output_capacity > 0 ? request->output_capacity : 1, 1);
    int64_t result = -ENOMEM;
    if (input != NULL && output != NULL) {
        memcpy(input, request->input, request->input_size);
        result = transform_bytes(path, input, request->input_size, output, request->output_capacity);
        if (result > 0)
            memcpy(request->output, output, (size_t)result);
    }
    free(output);
    free(input);
    return result;
}

AILA_FFI_EXPORT
int64_t aila_ffi_dispatch(int64_t operation, int64_t first, int64_t second, int64_t *core)
{
    switch (operation) {
    case AILA_FFI_EXIT: exit((int)first);
    case 1: last_error[0] = 0; return open_library(core, first);
    case 2: last_error[0] = 0; return lookup_symbol(core, first, second);
    case 3: return invoke(core, first);
    case 4: last_error[0] = 0; return close_library(first);
    case 5: return allocate_buffer(first);
    case 6: return release_buffer(first);
    case 7: return transfer_buffer(core, first, true);
    case 8: return transfer_buffer(core, first, false);
    case 9: {
        const struct symbol *symbol = find_symbol(first);
        return symbol == NULL ? -EBADF : (intptr_t)symbol->address;
    }
    case 10: return copy_error(core, first, second);
    case 11: {
        const union value value = {.f32 = (float)first};
        return read_result(&value, F32);
    }
    case 12: {
        const union value value = {.f64 = (double)first};
        return read_result(&value, F64);
    }
    case 13:
        if (first == 0 || atexit((void (*)(void))(uintptr_t)first) == 0)
            return 0;
        return -ENOMEM;
    case 14: return invoke_bytes((const struct bytes_request *)(uintptr_t)second,
                                 (const char *)(uintptr_t)first);
#ifdef _WIN32
    case 15: {
        const int64_t *args = (const int64_t *)(uintptr_t)second;
        const int64_t result = aila_windows_process(first, args, core);
        return result == -38 ? aila_windows_fs(first, args, core) : result;
    }
#endif
    case 16: return invoke_packed_bytes((const struct packed_bytes_request *)(uintptr_t)second,
                                       (const char *)(uintptr_t)first);
    default: return -AILA_ENOSYS;
    }
}
