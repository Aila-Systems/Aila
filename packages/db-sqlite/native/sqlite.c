#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sqlite3.h>

struct SQLite {
    __typeof__(sqlite3_open_v2) *open;
    __typeof__(sqlite3_close) *close;
    __typeof__(sqlite3_busy_timeout) *busy_timeout;
    __typeof__(sqlite3_limit) *limit;
    __typeof__(sqlite3_exec) *exec;
    __typeof__(sqlite3_set_authorizer) *set_authorizer;
    __typeof__(sqlite3_prepare_v2) *prepare;
    __typeof__(sqlite3_bind_parameter_count) *parameter_count;
    __typeof__(sqlite3_bind_null) *bind_null;
    __typeof__(sqlite3_bind_int64) *bind_int;
    __typeof__(sqlite3_bind_text) *bind_text;
    __typeof__(sqlite3_step) *step;
    __typeof__(sqlite3_finalize) *finalize;
    __typeof__(sqlite3_column_count) *column_count;
    __typeof__(sqlite3_column_type) *column_type;
    __typeof__(sqlite3_column_int64) *column_int;
    __typeof__(sqlite3_column_text) *column_text;
    __typeof__(sqlite3_column_bytes) *column_bytes;
};

static bool load_sqlite(void *library, struct SQLite *api)
{
#define LOAD(field, symbol) do { \
    api->field = dlsym(library, #symbol); \
    if (api->field == NULL) return false; \
} while (0)
    LOAD(open, sqlite3_open_v2);
    LOAD(close, sqlite3_close);
    LOAD(busy_timeout, sqlite3_busy_timeout);
    LOAD(limit, sqlite3_limit);
    LOAD(exec, sqlite3_exec);
    LOAD(set_authorizer, sqlite3_set_authorizer);
    LOAD(prepare, sqlite3_prepare_v2);
    LOAD(parameter_count, sqlite3_bind_parameter_count);
    LOAD(bind_null, sqlite3_bind_null);
    LOAD(bind_int, sqlite3_bind_int64);
    LOAD(bind_text, sqlite3_bind_text);
    LOAD(step, sqlite3_step);
    LOAD(finalize, sqlite3_finalize);
    LOAD(column_count, sqlite3_column_count);
    LOAD(column_type, sqlite3_column_type);
    LOAD(column_int, sqlite3_column_int64);
    LOAD(column_text, sqlite3_column_text);
    LOAD(column_bytes, sqlite3_column_bytes);
#undef LOAD
    return true;
}

static int sql_error(int result)
{
    switch (result & 255) {
    case SQLITE_OK: return 0;
    case SQLITE_BUSY:
    case SQLITE_LOCKED: return -EBUSY;
    case SQLITE_READONLY:
    case SQLITE_AUTH:
    case SQLITE_PERM: return -EACCES;
    case SQLITE_NOMEM: return -ENOMEM;
    case SQLITE_FULL: return -ENOSPC;
    case SQLITE_TOOBIG: return -E2BIG;
    case SQLITE_CONSTRAINT: return -EEXIST;
    case SQLITE_CANTOPEN: return -ENOENT;
    case SQLITE_CORRUPT:
    case SQLITE_NOTADB: return -EBADMSG;
    case SQLITE_ERROR:
    case SQLITE_RANGE:
    case SQLITE_MISMATCH: return -EINVAL;
    default: return -EIO;
    }
}

enum { SQL_NULL = 0, SQL_I64 = 1, SQL_TEXT = 2 };
enum { PATH_LIMIT = 4095, SQL_LIMIT = 4096, PARAM_LIMIT = 16, COLUMN_LIMIT = 32,
       STATEMENT_LIMIT = 32, INPUT_LIMIT = 65536, OUTPUT_LIMIT = 65536 };

struct Input {
    const uint8_t *next;
    size_t left;
};

static const uint8_t *read_bytes(struct Input *input, size_t length)
{
    if (length > input->left) return NULL;
    const uint8_t *start = input->next;
    input->next += length;
    input->left -= length;
    return start;
}

static int read_byte(struct Input *input)
{
    const uint8_t *byte = read_bytes(input, 1);
    return byte == NULL ? -1 : *byte;
}

static int read_u16(struct Input *input)
{
    const uint8_t *bytes = read_bytes(input, 2);
    return bytes == NULL ? -1 : bytes[0] + 256 * bytes[1];
}

static bool read_i64(struct Input *input, sqlite3_int64 *value)
{
    const uint8_t *bytes = read_bytes(input, 8);
    if (bytes == NULL) return false;
    uint64_t bits = 0;
    for (size_t i = 0; i < 8; ++i) bits |= (uint64_t)bytes[i] << (8 * i);
    memcpy(value, &bits, sizeof(bits));
    return true;
}

struct Output {
    uint8_t *next;
    size_t left;
};

static bool write_byte(struct Output *output, uint8_t byte)
{
    if (output->left == 0) return false;
    *output->next++ = byte;
    --output->left;
    return true;
}

static int bind_parameters(const struct SQLite *api, sqlite3_stmt *statement,
                           struct Input *input, int count)
{
    if (api->parameter_count(statement) != count) return -EINVAL;
    for (int index = 1; index <= count; ++index) {
        int result;
        switch (read_byte(input)) {
        case SQL_NULL:
            result = api->bind_null(statement, index);
            break;
        case SQL_I64: {
            sqlite3_int64 value;
            if (!read_i64(input, &value)) return -EINVAL;
            result = api->bind_int(statement, index, value);
            break;
        }
        case SQL_TEXT: {
            int length = read_u16(input);
            if (length < 0) return -EINVAL;
            const uint8_t *text = read_bytes(input, (size_t)length);
            if (text == NULL) return -EINVAL;
            result = api->bind_text(statement, index, (const char *)text, length, SQLITE_TRANSIENT);
            break;
        }
        default:
            return -EINVAL;
        }
        if (result != SQLITE_OK) return sql_error(result);
    }
    return 0;
}

static int write_row(const struct SQLite *api, sqlite3_stmt *statement,
                     struct Output *output, int index)
{
    int columns = api->column_count(statement);
    if (columns < 1 || columns > COLUMN_LIMIT) return -E2BIG;
    if (!write_byte(output, (uint8_t)index) || !write_byte(output, (uint8_t)columns)) return -ENOSPC;
    for (int column = 0; column < columns; ++column) {
        switch (api->column_type(statement, column)) {
        case SQLITE_NULL:
            if (!write_byte(output, SQL_NULL)) return -ENOSPC;
            break;
        case SQLITE_INTEGER: {
            if (!write_byte(output, SQL_I64) || output->left < 8) return -ENOSPC;
            uint64_t bits = (uint64_t)api->column_int(statement, column);
            for (size_t i = 0; i < 8; ++i) output->next[i] = (uint8_t)(bits >> (8 * i));
            output->next += 8;
            output->left -= 8;
            break;
        }
        case SQLITE_TEXT: {
            const uint8_t *text = api->column_text(statement, column);
            if (text == NULL) return -ENOMEM;
            int length = api->column_bytes(statement, column);
            if (length > UINT16_MAX) return -E2BIG;
            if (!write_byte(output, SQL_TEXT) || !write_byte(output, (uint8_t)length)
                || !write_byte(output, (uint8_t)(length >> 8)) || (size_t)length > output->left)
                return -ENOSPC;
            memcpy(output->next, text, (size_t)length);
            output->next += length;
            output->left -= (size_t)length;
            break;
        }
        default:
            return -ENOTSUP;
        }
    }
    return 0;
}

static bool sql_space(const char *tail, const char *end)
{
    while (tail < end) {
        unsigned char byte = (unsigned char)*tail++;
        if (byte != ' ' && (byte < '\t' || byte > '\r')) return false;
    }
    return true;
}

static int prepare_bound_statement(const struct SQLite *api, sqlite3 *database,
                                   struct Input *input, sqlite3_stmt **statement)
{
    int length = read_u16(input);
    if (length < 1 || length > SQL_LIMIT) return -EINVAL;
    const uint8_t *sql = read_bytes(input, (size_t)length);
    int parameters = read_byte(input);
    if (sql == NULL || memchr(sql, 0, (size_t)length) != NULL || parameters < 0 || parameters > PARAM_LIMIT)
        return -EINVAL;
    const char *tail = NULL;
    int status = sql_error(api->prepare(database, (const char *)sql, length, statement, &tail));
    if (status == 0) {
        if (*statement == NULL || !sql_space(tail, (const char *)sql + length)) status = -EINVAL;
        else status = bind_parameters(api, *statement, input, parameters);
    }
    return status;
}

static int execute_statement(const struct SQLite *api, sqlite3 *database, struct Input *input,
                             struct Output *output, int index)
{
    sqlite3_stmt *statement = NULL;
    int status = prepare_bound_statement(api, database, input, &statement);
    if (status == 0) {
        int result;
        while ((result = api->step(statement)) == SQLITE_ROW) {
            status = write_row(api, statement, output, index);
            if (status != 0) break;
        }
        if (status == 0 && result != SQLITE_DONE) status = sql_error(result);
    }
    int closed = sql_error(api->finalize(statement));
    return status != 0 ? status : closed;
}

static int authorizer(void *context, int action, const char *first, const char *second,
                      const char *database, const char *trigger)
{
    (void)context; (void)first; (void)second; (void)database; (void)trigger;
    // The driver controls the transaction and keeps SQL in the selected database.
    switch (action) {
    case SQLITE_TRANSACTION:
    case SQLITE_SAVEPOINT:
    case SQLITE_ATTACH:
    case SQLITE_DETACH:
    case SQLITE_PRAGMA:
        return SQLITE_DENY;
    default:
        return SQLITE_OK;
    }
}

static int execute_batch(const struct SQLite *api, const char *path, bool writable,
                         struct Input *input, struct Output *output, int statements)
{
    sqlite3 *database = NULL;
    int flags = writable ? SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE : SQLITE_OPEN_READONLY;
    int status = sql_error(api->open(path, &database, flags | SQLITE_OPEN_PRIVATECACHE, NULL));
    if (status != 0) {
        if (database != NULL) api->close(database);
        return status;
    }
    api->limit(database, SQLITE_LIMIT_LENGTH, 1024 * 1024);
    status = sql_error(api->busy_timeout(database, 500));
    if (status == 0) status = sql_error(api->exec(database, writable ? "BEGIN IMMEDIATE" : "BEGIN", NULL, NULL, NULL));
    if (status == 0) status = sql_error(api->set_authorizer(database, authorizer, NULL));
    for (int index = 0; status == 0 && index < statements; ++index) {
        status = execute_statement(api, database, input, output, index);
    }
    if (status == 0 && input->left != 0) status = -EINVAL;
    api->set_authorizer(database, NULL, NULL);
    if (status == 0) status = sql_error(api->exec(database, "COMMIT", NULL, NULL, NULL));
    if (status != 0) api->exec(database, "ROLLBACK", NULL, NULL, NULL);
    int closed = sql_error(api->close(database));
    return status != 0 ? status : closed;
}

static int64_t execute_request(const struct SQLite *api, const uint8_t *bytes, size_t length,
                               uint8_t *target, size_t capacity)
{
    if (length == 0) {
        if (capacity == 0) return -ENOSPC;
        target[0] = 1;
        return 1;
    }
    struct Input input = {bytes, length};
    struct Output output = {target, capacity};
    if (read_byte(&input) != 1) return -EINVAL;
    int flags = read_byte(&input);
    int statements = read_byte(&input);
    int path_length = read_u16(&input);
    if ((flags != 0 && flags != 1) || statements < 1 || statements > STATEMENT_LIMIT
        || path_length < 1 || path_length > PATH_LIMIT) return -EINVAL;
    const uint8_t *path_bytes = read_bytes(&input, (size_t)path_length);
    if (path_bytes == NULL || memchr(path_bytes, 0, (size_t)path_length) != NULL) return -EINVAL;
    char path[PATH_LIMIT + 1];
    memcpy(path, path_bytes, (size_t)path_length);
    path[path_length] = 0;
    int status = execute_batch(api, path, flags == 1, &input, &output, statements);
    if (status < 0) return status;
    return (int64_t)(capacity - output.left);
}

#include "scopes.h"

int64_t aila_bytes_v1(const uint8_t *bytes, size_t length, uint8_t *target, size_t capacity)
{
    if (length != 0 && bytes[0] == DB_WIRE_FORMAT) return execute_scoped_request(bytes, length, target, capacity);
    if (length > INPUT_LIMIT || capacity > OUTPUT_LIMIT) return -E2BIG;
    void *library = dlopen("libsqlite3.so.0", RTLD_NOW | RTLD_LOCAL);
    if (library == NULL) return -ENOSYS;
    struct SQLite api;
    int64_t status = -ENOSYS;
    if (load_sqlite(library, &api)) status = execute_request(&api, bytes, length, target, capacity);
    dlclose(library);
    return status;
}
