#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <openssl/evp.h>
#include <zlib.h>

enum Mode { ENCODE = 1, DECODE = 2, FINGERPRINT = 3 };
enum Command { START = 1, STEP = 2, CLOSE = 3 };
enum { STREAMS = 16, MAX_BLOCK = 16384, SHA256_SIZE = 32, DIGEST_SIZE = 4 + SHA256_SIZE };

static struct {
    void *library;
    __typeof__(zlibVersion) *version;
    __typeof__(deflateInit2_) *deflate_init;
    __typeof__(deflate) *deflate_step;
    __typeof__(deflateEnd) *deflate_end;
    __typeof__(inflateInit2_) *inflate_init;
    __typeof__(inflate) *inflate_step;
    __typeof__(inflateReset) *inflate_reset;
    __typeof__(inflateEnd) *inflate_end;
    __typeof__(crc32) *crc;
} zlib;

static struct {
    void *library;
    __typeof__(EVP_MD_CTX_new) *new_context;
    __typeof__(EVP_MD_CTX_free) *free_context;
    __typeof__(EVP_sha256) *sha256;
    __typeof__(EVP_DigestInit_ex) *initialize;
    __typeof__(EVP_DigestUpdate) *update;
    __typeof__(EVP_DigestFinal_ex) *finish;
} crypto;

#define LOAD(provider, field, symbol) do { \
    provider.field = dlsym(library, #symbol); \
    if (provider.field == NULL) { dlclose(library); return false; } \
} while (0)

static bool load_zlib(void)
{
    if (zlib.library != NULL) return true;
    void *library = dlopen("libz.so.1", RTLD_NOW | RTLD_LOCAL);
    if (library == NULL) return false;
    LOAD(zlib, version, zlibVersion);
    LOAD(zlib, deflate_init, deflateInit2_);
    LOAD(zlib, deflate_step, deflate);
    LOAD(zlib, deflate_end, deflateEnd);
    LOAD(zlib, inflate_init, inflateInit2_);
    LOAD(zlib, inflate_step, inflate);
    LOAD(zlib, inflate_reset, inflateReset);
    LOAD(zlib, inflate_end, inflateEnd);
    LOAD(zlib, crc, crc32);
    zlib.library = library;
    return true;
}

static bool load_crypto(void)
{
    if (crypto.library != NULL) return true;
    void *library = dlopen("libcrypto.so.3", RTLD_NOW | RTLD_LOCAL);
    if (library == NULL) return false;
    LOAD(crypto, new_context, EVP_MD_CTX_new);
    LOAD(crypto, free_context, EVP_MD_CTX_free);
    LOAD(crypto, sha256, EVP_sha256);
    LOAD(crypto, initialize, EVP_DigestInit_ex);
    LOAD(crypto, update, EVP_DigestUpdate);
    LOAD(crypto, finish, EVP_DigestFinal_ex);
    crypto.library = library;
    return true;
}
#undef LOAD

struct Stream {
    uint32_t id;
    enum Mode mode;
    bool finished;
    bool member_end;
    z_stream zipper;
    uLong crc32;
    EVP_MD_CTX *digest;
};

static struct Stream active[STREAMS];
static uint32_t next_id = 1;

static uint32_t read_u32(const uint8_t *where)
{
    return (uint32_t)where[0] | (uint32_t)where[1] << 8
        | (uint32_t)where[2] << 16 | (uint32_t)where[3] << 24;
}

static void write_u32(uint8_t *where, uint32_t value)
{
    for (size_t index = 0; index < 4; ++index) where[index] = (uint8_t)(value >> (8 * index));
}

static int decode_status(int status)
{
    switch (status) {
    case Z_MEM_ERROR: return -ENOMEM;
    case Z_DATA_ERROR:
    case Z_NEED_DICT: return -EBADMSG;
    case Z_VERSION_ERROR: return -EPROTONOSUPPORT;
    default: return -EIO;
    }
}

static void close_stream(struct Stream *stream)
{
    if (stream->mode == ENCODE) zlib.deflate_end(&stream->zipper);
    else if (stream->mode == DECODE) zlib.inflate_end(&stream->zipper);
    else crypto.free_context(stream->digest);
    memset(stream, 0, sizeof(*stream));
}

static struct Stream *find_stream(uint32_t id)
{
    if (id == 0) return NULL;
    for (size_t index = 0; index < STREAMS; ++index) {
        if (active[index].id == id) return &active[index];
    }
    return NULL;
}

static int start(struct Stream *stream, enum Mode mode, int level)
{
    if (mode == FINGERPRINT) {
        if (!load_crypto()) return -ENOSYS;
        stream->digest = crypto.new_context();
        if (stream->digest == NULL) return -ENOMEM;
        if (crypto.initialize(stream->digest, crypto.sha256(), NULL) != 1) {
            crypto.free_context(stream->digest);
            return -EIO;
        }
        stream->crc32 = zlib.crc(0, Z_NULL, 0);
        return 0;
    }
    const char *version = zlib.version();
    int result;
    if (mode == ENCODE) {
        result = zlib.deflate_init(&stream->zipper, level, Z_DEFLATED, 15 + 16, 8,
                                   Z_DEFAULT_STRATEGY, version, (int)sizeof(stream->zipper));
    } else {
        result = zlib.inflate_init(&stream->zipper, 15 + 16, version, (int)sizeof(stream->zipper));
    }
    return result == Z_OK ? 0 : decode_status(result);
}

static int make_stream(int mode, int level, uint8_t *output, size_t capacity)
{
    if (mode < ENCODE || mode > FINGERPRINT || level > 9 || capacity < 4) return -EINVAL;
    if (next_id == 0) return -EOVERFLOW;
    for (size_t index = 0; index < STREAMS; ++index) {
        struct Stream *stream = &active[index];
        if (stream->id != 0) continue;
        memset(stream, 0, sizeof(*stream));
        int status = start(stream, (enum Mode)mode, level);
        if (status != 0) return status;
        stream->mode = (enum Mode)mode;
        stream->id = next_id++;
        write_u32(output, stream->id);
        return 4;
    }
    return -EBUSY;
}

static int step_fingerprint(struct Stream *stream, bool finish, const uint8_t *input,
                            size_t length, uint8_t *output, size_t capacity)
{
    if (!finish) {
        if (crypto.update(stream->digest, input, length) != 1) return -EIO;
        stream->crc32 = zlib.crc(stream->crc32, input, (uInt)length);
        return 0;
    }
    if (capacity < DIGEST_SIZE) return -ENOSPC;
    unsigned int size = 0;
    if (crypto.finish(stream->digest, output + 4, &size) != 1 || size != SHA256_SIZE)
        return -EIO;
    write_u32(output, (uint32_t)stream->crc32);
    stream->finished = true;
    return DIGEST_SIZE;
}

static int step_gzip(struct Stream *stream, bool finish, const uint8_t *input, size_t length,
                     uint8_t *output, size_t capacity, size_t *consumed)
{
    if (capacity == 0) return -ENOSPC;
    if (stream->member_end) {
        if (finish) {
            stream->finished = true;
            return 0;
        }
        int reset = zlib.inflate_reset(&stream->zipper);
        if (reset != Z_OK) return decode_status(reset);
        stream->member_end = false;
    }

    z_stream *zipper = &stream->zipper;
    zipper->next_in = (Bytef *)(uintptr_t)input;
    zipper->avail_in = (uInt)length;
    zipper->next_out = output;
    zipper->avail_out = (uInt)capacity;
    bool writing = stream->mode == ENCODE;
    int result = writing ? zlib.deflate_step(zipper, finish ? Z_FINISH : Z_NO_FLUSH)
                         : zlib.inflate_step(zipper, Z_NO_FLUSH);
    *consumed = length - zipper->avail_in;
    size_t produced = capacity - zipper->avail_out;
    // The FFI buffers expire when this call returns.
    zipper->next_in = Z_NULL;
    zipper->next_out = Z_NULL;
    zipper->avail_in = 0;
    zipper->avail_out = 0;

    if (result == Z_STREAM_END) {
        if (writing || finish) stream->finished = true;
        else stream->member_end = true;
    } else if (result != Z_OK && result != Z_BUF_ERROR) {
        return decode_status(result);
    } else if (*consumed == 0 && produced == 0) {
        return !writing && finish ? -EBADMSG : -EIO;
    }
    return (int)produced;
}

static int step(struct Stream *stream, bool finish, const uint8_t *input, size_t length,
                uint8_t *output, size_t capacity)
{
    if (stream->finished || capacity < 3 || capacity > MAX_BLOCK + 4
        || length > MAX_BLOCK || finish != (length == 0)) return -EINVAL;
    size_t consumed = length;
    int result;
    if (stream->mode == FINGERPRINT) {
        result = step_fingerprint(stream, finish, input, length, output + 3, capacity - 3);
    } else {
        result = step_gzip(stream, finish, input, length, output + 3, capacity - 3, &consumed);
    }
    if (result < 0) return result;
    output[0] = (uint8_t)consumed;
    output[1] = (uint8_t)(consumed >> 8);
    output[2] = stream->finished ? 1 : 0;
    return 3 + result;
}

int64_t ailang_bytes_v1(const uint8_t *input, size_t length, uint8_t *output, size_t capacity)
{
    if (!load_zlib()) return -ENOSYS;
    if (length == 0) {
        if (capacity == 0) return -ENOSPC;
        output[0] = 1;
        return 1;
    }
    if (input[0] == START) {
        if (length != 3) return -EINVAL;
        return make_stream(input[1], input[2], output, capacity);
    }
    if (length < 5) return -EINVAL;
    struct Stream *stream = find_stream(read_u32(input + 1));
    if (stream == NULL) return -ENOENT;
    if (input[0] == CLOSE && length == 5 && capacity == 0) {
        close_stream(stream);
        return 0;
    }
    if (input[0] == STEP && length >= 6 && input[5] <= 1)
        return step(stream, input[5] != 0, input + 6, length - 6, output, capacity);
    return -EINVAL;
}
