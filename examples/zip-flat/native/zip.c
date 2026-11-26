#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>

enum Command { OPEN = 1, CLOSE, ENTRY, READ };
enum { ARCHIVE_LIMIT = 4 * 1024 * 1024, EXPANDED_LIMIT = 64 * 1024 * 1024,
       FILES_LIMIT = 128, BLOCK = 16384, OPEN_LIMIT = 4 };

static struct {
    void *library;
    __typeof__(zlibVersion) *version;
    __typeof__(inflateInit2_) *start;
    __typeof__(inflate) *step;
    __typeof__(inflateEnd) *end;
    __typeof__(crc32) *crc;
} zlib;

static bool load_zlib(void)
{
    if (zlib.library != NULL) return true;
    void *library = dlopen("libz.so.1", RTLD_NOW | RTLD_LOCAL);
    if (library == NULL) return false;
#define LOAD(field, name) do { \
    zlib.field = dlsym(library, #name); \
    if (zlib.field == NULL) { dlclose(library); return false; } \
} while (0)
    LOAD(version, zlibVersion);
    LOAD(start, inflateInit2_);
    LOAD(step, inflate);
    LOAD(end, inflateEnd);
    LOAD(crc, crc32);
#undef LOAD
    zlib.library = library;
    return true;
}

struct Entry {
    uint32_t local;
    uint32_t data;
    uint32_t name;
    uint32_t compressed;
    uint32_t expanded;
    uint32_t crc;
    uint16_t length;
    uint16_t method;
};

struct Archive {
    uint32_t id;
    uint8_t *bytes;
    struct Entry entries[FILES_LIMIT];
    uint16_t files;
    uint32_t expanded;
    bool inflating;
    uint16_t selected;
    uint32_t position;
    z_stream stream;
};

static struct Archive open_archives[OPEN_LIMIT];
static uint32_t next_id = 1;

static uint16_t u16(const uint8_t *data)
{
    return (uint16_t)(data[0] | (uint16_t)data[1] << 8);
}

static uint32_t u32(const uint8_t *data)
{
    return (uint32_t)data[0] | (uint32_t)data[1] << 8
        | (uint32_t)data[2] << 16 | (uint32_t)data[3] << 24;
}

static void write_u32(uint8_t *output, uint32_t value)
{
    for (size_t i = 0; i < 4; ++i) output[i] = (uint8_t)(value >> (8 * i));
}

static bool bounded_name(const uint8_t *name, size_t length)
{
    if (length == 0 || length > 255) return false;
    if (name[0] == '.' && (length == 1 || (length == 2 && name[1] == '.'))) return false;
    for (size_t i = 0; i < length; ++i) {
        uint8_t byte = name[i];
        if (byte < 32 || byte == 127 || byte == '/' || byte == '\\' || byte == ':') return false;
    }
    return true;
}

static int member_header(const uint8_t *bytes, size_t central, size_t offset,
                         size_t end, struct Entry *member)
{
    if (end - offset < 46 || u32(bytes + offset) != UINT32_C(0x02014b50)) return -EBADMSG;
    const uint8_t *header = bytes + offset;
    uint16_t name_size = u16(header + 28);
    if (name_size > end - offset - 46) return -EBADMSG;
    if (!bounded_name(header + 46, name_size)) return -EINVAL;

    uint16_t flags = u16(header + 8);
    uint16_t method = u16(header + 10);
    uint8_t host = header[5];
    uint32_t attributes = u32(header + 38);
    uint32_t kind = attributes >> 16 & 0170000;
    if ((host != 0 && host != 3 && host != 19) || (attributes & 0x18) != 0
        || (kind != 0 && kind != 0100000)) return -EOPNOTSUPP;
    if ((method != 0 && method != 8) || (flags & ~(method == 8 ? 0x806 : 0x800)) != 0
        || u16(header + 6) > 20 || u16(header + 30) != 0 || u16(header + 32) != 0
        || u16(header + 34) != 0) return -EOPNOTSUPP;

    member->local = u32(header + 42);
    member->name = (uint32_t)(offset + 46);
    member->length = name_size;
    member->method = method;
    member->compressed = u32(header + 20);
    member->expanded = u32(header + 24);
    member->crc = u32(header + 16);
    if (member->local > central || central - member->local < 30) return -EBADMSG;
    const uint8_t *local = bytes + member->local;
    if (u32(local) != UINT32_C(0x04034b50) || u16(local + 4) != u16(header + 6)
        || u16(local + 6) != flags || u16(local + 8) != method || u32(local + 14) != member->crc
        || u32(local + 18) != member->compressed || u32(local + 22) != member->expanded
        || u16(local + 26) != name_size) return -EBADMSG;
    if (u16(local + 28) != 0) return -EOPNOTSUPP;
    size_t first = member->local + 30;
    if (name_size > central - first || memcmp(local + 30, header + 46, name_size) != 0)
        return -EBADMSG;
    member->data = (uint32_t)(first + name_size);
    if (member->compressed > central - member->data
        || (method == 0 && member->compressed != member->expanded)) return -EBADMSG;
    return (int)(46 + name_size);
}

static int order_local(const void *left, const void *right)
{
    const struct Entry *a = left;
    const struct Entry *b = right;
    return (a->local > b->local) - (a->local < b->local);
}

static int scan(struct Archive *archive, size_t length, uint16_t max_files, uint32_t max_expanded)
{
    if (length < 22) return -EBADMSG;
    const uint8_t *bytes = archive->bytes;
    size_t end = length - 22;
    const uint8_t *directory = bytes + end;
    if (u32(directory) != UINT32_C(0x06054b50) || u16(directory + 20) != 0) return -EBADMSG;
    uint16_t count = u16(directory + 10);
    if (u16(directory + 4) != 0 || u16(directory + 6) != 0
        || u16(directory + 8) != count || count == UINT16_MAX) return -EOPNOTSUPP;
    if (count > max_files) return -E2BIG;
    uint32_t central = u32(directory + 16);
    if (central > end || u32(directory + 12) != end - central) return -EBADMSG;

    size_t offset = central;
    uint32_t expanded = 0;
    for (uint16_t i = 0; i < count; ++i) {
        struct Entry *item = &archive->entries[i];
        int size = member_header(bytes, central, offset, end, item);
        if (size < 0) return size;
        if (item->expanded > max_expanded - expanded) return -EFBIG;
        expanded += item->expanded;
        offset += (size_t)size;
        for (uint16_t j = 0; j < i; ++j) {
            const struct Entry *earlier = &archive->entries[j];
            if (item->length == earlier->length
                && memcmp(bytes + item->name, bytes + earlier->name, item->length) == 0) return -EEXIST;
        }
    }
    if (offset != end) return -EBADMSG;

    qsort(archive->entries, count, sizeof(archive->entries[0]), order_local);
    offset = 0;
    for (uint16_t i = 0; i < count; ++i) {
        const struct Entry *item = &archive->entries[i];
        if (offset != item->local) return -EBADMSG;
        offset = item->data + item->compressed;
    }
    if (offset != central) return -EBADMSG;
    archive->files = count;
    archive->expanded = expanded;
    return 0;
}

static int prepare(z_stream *stream, uint8_t *data, uint32_t size)
{
    memset(stream, 0, sizeof(*stream));
    int status = zlib.start(stream, -15, zlib.version(), (int)sizeof(*stream));
    if (status != Z_OK) return status == Z_MEM_ERROR ? -ENOMEM : -EBADMSG;
    stream->next_in = data;
    stream->avail_in = size;
    return 0;
}

static int verify_entry(struct Archive *archive, const struct Entry *entry)
{
    uint8_t *data = archive->bytes + entry->data;
    uLong crc = zlib.crc(0, Z_NULL, 0);
    if (entry->method == 0)
        return zlib.crc(crc, data, entry->compressed) == entry->crc ? 0 : -EBADMSG;

    z_stream stream;
    int status = prepare(&stream, data, entry->compressed);
    if (status != 0) return status;
    uint32_t produced = 0;
    uint8_t block[BLOCK];
    status = -EBADMSG;
    for (;;) {
        uint32_t remaining = entry->expanded - produced;
        uInt capacity = remaining < BLOCK ? remaining + 1 : BLOCK;
        uInt input_before = stream.avail_in;
        stream.next_out = block;
        stream.avail_out = capacity;
        int code = zlib.step(&stream, Z_NO_FLUSH);
        uInt size = capacity - stream.avail_out;
        if (size > remaining) break;
        crc = zlib.crc(crc, block, size);
        produced += size;
        if (code == Z_STREAM_END) {
            if (stream.avail_in == 0 && produced == entry->expanded && crc == entry->crc) status = 0;
            break;
        }
        if (code == Z_MEM_ERROR) { status = -ENOMEM; break; }
        if (code != Z_OK || (size == 0 && input_before == stream.avail_in)) break;
    }
    zlib.end(&stream);
    return status;
}

static void stop(struct Archive *archive)
{
    if (archive->inflating) zlib.end(&archive->stream);
    archive->inflating = false;
}

static void dispose(struct Archive *archive)
{
    stop(archive);
    free(archive->bytes);
    memset(archive, 0, sizeof(*archive));
}

static int open_archive(const uint8_t *input, size_t length, uint8_t *output, size_t capacity)
{
    if (length < 7 || length - 7 > ARCHIVE_LIMIT) return -E2BIG;
    uint16_t max_files = u16(input + 1);
    uint32_t max_expanded = u32(input + 3);
    if (max_files < 1 || max_files > FILES_LIMIT || max_expanded > EXPANDED_LIMIT) return -EINVAL;
    if (capacity < 10) return -ENOSPC;
    if (next_id == 0) return -EOVERFLOW;
    struct Archive *archive = NULL;
    for (size_t i = 0; i < OPEN_LIMIT; ++i) {
        if (open_archives[i].id == 0) { archive = &open_archives[i]; break; }
    }
    if (archive == NULL) return -EBUSY;
    if (length - 7 < 22) return -EBADMSG;

    archive->bytes = malloc(length - 7);
    if (archive->bytes == NULL) return -ENOMEM;
    memcpy(archive->bytes, input + 7, length - 7);
    int status = scan(archive, length - 7, max_files, max_expanded);
    for (uint16_t i = 0; status == 0 && i < archive->files; ++i) {
        status = verify_entry(archive, &archive->entries[i]);
    }
    if (status < 0) { dispose(archive); return status; }

    archive->id = next_id++;
    archive->selected = UINT16_MAX;
    write_u32(output, archive->id);
    output[4] = (uint8_t)archive->files;
    output[5] = (uint8_t)(archive->files >> 8);
    write_u32(output + 6, archive->expanded);
    return 10;
}

static struct Archive *lookup(uint32_t id)
{
    if (id == 0) return NULL;
    for (size_t i = 0; i < OPEN_LIMIT; ++i) {
        if (open_archives[i].id == id) return &open_archives[i];
    }
    return NULL;
}

static int entry_info(const struct Archive *archive, uint16_t index, uint8_t *output, size_t capacity)
{
    if (index >= archive->files) return -EINVAL;
    const struct Entry *entry = &archive->entries[index];
    if (capacity < (size_t)entry->length + 4) return -ENOSPC;
    write_u32(output, entry->expanded);
    memcpy(output + 4, archive->bytes + entry->name, entry->length);
    return entry->length + 4;
}

static int read_entry(struct Archive *archive, uint16_t index, uint32_t offset,
                      uint8_t *output, size_t capacity)
{
    if (index >= archive->files || capacity == 0 || capacity > BLOCK) return -EINVAL;
    const struct Entry *entry = &archive->entries[index];
    if (offset >= entry->expanded) return -EINVAL;
    uint32_t wanted = entry->expanded - offset;
    if (wanted > capacity) wanted = (uint32_t)capacity;
    uint8_t *data = archive->bytes + entry->data;
    if (entry->method == 0) {
        memcpy(output, data + offset, wanted);
        return (int)wanted;
    }

    if (offset == 0) {
        stop(archive);
        int status = prepare(&archive->stream, data, entry->compressed);
        if (status != 0) return status;
        archive->inflating = true;
        archive->selected = index;
        archive->position = 0;
    }
    if (!archive->inflating || archive->selected != index || offset != archive->position)
        return -EINVAL;
    z_stream *stream = &archive->stream;
    stream->next_out = output;
    stream->avail_out = wanted;
    int status = zlib.step(stream, Z_NO_FLUSH);
    uint32_t size = wanted - stream->avail_out;
    stream->next_out = Z_NULL;
    stream->avail_out = 0;
    if (status == Z_MEM_ERROR) return -ENOMEM;
    if ((status != Z_OK && status != Z_STREAM_END) || size == 0) return -EBADMSG;
    archive->position += size;
    if (status == Z_STREAM_END && archive->position != entry->expanded) return -EBADMSG;
    if (archive->position == entry->expanded) stop(archive);
    return (int)size;
}

int64_t ailang_bytes_v1(const uint8_t *input, size_t length, uint8_t *output, size_t capacity)
{
    if (!load_zlib()) return -ENOSYS;
    if (length == 0) {
        if (capacity < 1) return -ENOSPC;
        output[0] = 1;
        return 1;
    }
    if (input[0] == OPEN) return open_archive(input, length, output, capacity);
    if (length < 5) return -EINVAL;
    struct Archive *archive = lookup(u32(input + 1));
    if (archive == NULL) return -ENOENT;
    if (input[0] == CLOSE && length == 5 && capacity == 0) { dispose(archive); return 0; }
    if (input[0] == ENTRY && length == 7) return entry_info(archive, u16(input + 5), output, capacity);
    if (input[0] == READ && length == 11)
        return read_entry(archive, u16(input + 5), u32(input + 7), output, capacity);
    return -EINVAL;
}
