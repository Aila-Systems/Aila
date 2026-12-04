/* Internal byte protocol for the safe Aila database adapters. */
#ifndef AILA_DB_WIRE_H
#define AILA_DB_WIRE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

enum { DB_WIRE_FORMAT = 0x44 };

enum DbOperation {
    DB_OPEN = 1, DB_CLOSE, DB_BEGIN, DB_COMMIT, DB_ROLLBACK, DB_PREPARE, DB_RELEASE, DB_EXECUTE, DB_QUERY, DB_NEXT, DB_FINISH
};

enum DbStatus {
    DB_SUCCESS, DB_CONNECT, DB_AUTHENTICATION, DB_TIMEOUT, DB_CONSTRAINT, DB_BIND_OR_TYPE,
    DB_BUSY_OR_CONFLICT, DB_UNSUPPORTED, DB_CLOSED, DB_INVALID_STATE, DB_COMMIT_UNKNOWN, DB_CAPACITY, DB_DRIVER
};

enum DbKind { DB_NULL, DB_BOOL, DB_INTEGER, DB_FLOAT, DB_TEXT, DB_BYTES };
enum DbTransport { DB_LOCAL, DB_VERIFIED_TCP };
enum DbCursorMode { DB_STREAMED = 1, DB_BUFFERED };

struct DbReader {
    const uint8_t *next;
    size_t left;
};

struct DbWriter {
    uint8_t *next;
    size_t left;
};

struct DbSpan {
    const uint8_t *data;
    uint32_t length;
};

struct DbRequest {
    int operation;
    int64_t session;
    int64_t statement;
    struct DbReader payload;
};

struct DbOpenConfig {
    int transport;
    int64_t port;
    int64_t connect_timeout_ms;
    int64_t query_timeout_ms;
    struct DbSpan database;
    struct DbSpan host;
    struct DbSpan user;
    struct DbSpan password;
    struct DbSpan root_certificate;
};

struct DbCell {
    int kind;
    int64_t integer;
    double number;
    struct DbSpan data;
};

static inline char *db_copy_c_string(struct DbSpan value)
{
    if (memchr(value.data, 0, value.length) != NULL) return NULL;
    char *text = malloc((size_t)value.length + 1);
    if (text == NULL) return NULL;
    memcpy(text, value.data, value.length);
    text[value.length] = 0;
    return text;
}

static inline const uint8_t *db_take(struct DbReader *reader, size_t length)
{
    if (length > reader->left) return NULL;
    const uint8_t *start = reader->next;
    reader->next += length;
    reader->left -= length;
    return start;
}

static inline int db_read_byte(struct DbReader *reader)
{
    const uint8_t *byte = db_take(reader, 1);
    return byte == NULL ? -1 : *byte;
}

static inline bool db_read_u32(struct DbReader *reader, uint32_t *value)
{
    const uint8_t *bytes = db_take(reader, 4);
    if (bytes == NULL) return false;
    *value = (uint32_t)bytes[0] | (uint32_t)bytes[1] << 8 | (uint32_t)bytes[2] << 16 | (uint32_t)bytes[3] << 24;
    return true;
}

static inline bool db_read_i64(struct DbReader *reader, int64_t *value)
{
    const uint8_t *bytes = db_take(reader, 8);
    if (bytes == NULL) return false;
    uint64_t bits = 0;
    for (size_t byte = 0; byte < 8; ++byte) bits |= (uint64_t)bytes[byte] << (8 * byte);
    memcpy(value, &bits, sizeof(bits));
    return true;
}

static inline bool db_read_span(struct DbReader *reader, struct DbSpan *value)
{
    if (!db_read_u32(reader, &value->length)) return false;
    value->data = db_take(reader, value->length);
    return value->data != NULL;
}

static inline bool db_read_request(const uint8_t *data, size_t size, struct DbRequest *request)
{
    struct DbReader reader = {data, size};
    if (db_read_byte(&reader) != DB_WIRE_FORMAT) return false;
    request->operation = db_read_byte(&reader);
    if (request->operation < DB_OPEN || request->operation > DB_FINISH) return false;
    if (!db_read_i64(&reader, &request->session) || !db_read_i64(&reader, &request->statement)) return false;
    request->payload = reader;
    return true;
}

static inline bool db_read_config(struct DbReader *reader, struct DbOpenConfig *config)
{
    config->transport = db_read_byte(reader);
    return (config->transport == DB_LOCAL || config->transport == DB_VERIFIED_TCP) &&
        db_read_i64(reader, &config->port) && db_read_i64(reader, &config->connect_timeout_ms) &&
        db_read_i64(reader, &config->query_timeout_ms) &&
        config->port >= 0 && config->port <= UINT16_MAX &&
        config->connect_timeout_ms >= 0 && config->query_timeout_ms >= 0 &&
        db_read_span(reader, &config->database) && db_read_span(reader, &config->host) &&
        db_read_span(reader, &config->user) && db_read_span(reader, &config->password) &&
        db_read_span(reader, &config->root_certificate) && reader->left == 0;
}

static inline bool db_read_value(struct DbReader *reader, struct DbCell *value)
{
    value->kind = db_read_byte(reader);
    switch (value->kind) {
    case DB_NULL: return true;
    case DB_BOOL:
        value->integer = db_read_byte(reader);
        return value->integer == 0 || value->integer == 1;
    case DB_INTEGER: return db_read_i64(reader, &value->integer);
    case DB_FLOAT: {
        int64_t bits;
        if (!db_read_i64(reader, &bits)) return false;
        _Static_assert(sizeof(double) == sizeof(bits), "database wire expects binary64");
        memcpy(&value->number, &bits, sizeof(bits));
        return true;
    }
    case DB_TEXT:
    case DB_BYTES: return db_read_span(reader, &value->data);
    default: return false;
    }
}

static inline uint8_t *db_reserve(struct DbWriter *writer, size_t length)
{
    if (length > writer->left) return NULL;
    uint8_t *start = writer->next;
    writer->next += length;
    writer->left -= length;
    return start;
}

static inline bool db_write_byte(struct DbWriter *writer, uint8_t value)
{
    uint8_t *output = db_reserve(writer, 1);
    if (output == NULL) return false;
    *output = value;
    return true;
}

static inline bool db_write_u32(struct DbWriter *writer, uint32_t value)
{
    uint8_t *output = db_reserve(writer, 4);
    if (output == NULL) return false;
    for (size_t byte = 0; byte < 4; ++byte) output[byte] = (uint8_t)(value >> (8 * byte));
    return true;
}

static inline bool db_write_i64(struct DbWriter *writer, int64_t value)
{
    uint8_t *output = db_reserve(writer, 8);
    if (output == NULL) return false;
    const uint64_t bits = (uint64_t)value;
    for (size_t byte = 0; byte < 8; ++byte) output[byte] = (uint8_t)(bits >> (8 * byte));
    return true;
}

static inline bool db_write_span(struct DbWriter *writer, struct DbSpan value)
{
    if (!db_write_u32(writer, value.length)) return false;
    uint8_t *output = db_reserve(writer, value.length);
    if (output == NULL) return false;
    if (value.length != 0) memcpy(output, value.data, value.length);
    return true;
}

static inline bool db_write_value(struct DbWriter *writer, const struct DbCell *value)
{
    if (!db_write_byte(writer, (uint8_t)value->kind)) return false;
    switch (value->kind) {
    case DB_NULL: return true;
    case DB_BOOL: return db_write_byte(writer, (uint8_t)value->integer);
    case DB_INTEGER: return db_write_i64(writer, value->integer);
    case DB_FLOAT: {
        int64_t bits;
        memcpy(&bits, &value->number, sizeof(bits));
        return db_write_i64(writer, bits);
    }
    case DB_TEXT:
    case DB_BYTES: return db_write_span(writer, value->data);
    default: return false;
    }
}

static inline bool db_write_error(struct DbWriter *writer, enum DbStatus status, bool has_native_code, int64_t code,
                                  const char *sql_state)
{
    const struct DbSpan state = {(const uint8_t *)sql_state, sql_state == NULL ? 0u : 5u};
    return db_write_byte(writer, (uint8_t)status) && db_write_byte(writer, has_native_code) &&
        (!has_native_code || db_write_i64(writer, code)) && db_write_span(writer, state);
}

#endif
