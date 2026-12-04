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

enum { SESSION_FORMAT = 2 };
enum SessionOperation {
    SESSION_OPEN = 1, SESSION_BEGIN, SESSION_EXECUTE, SESSION_QUERY, SESSION_NEXT,
    SESSION_FINISH_CURSOR, SESSION_ROLLBACK, SESSION_CLOSE
};

struct Session {
    sqlite3_int64 id;
    void *library;
    struct SQLite api;
    __typeof__(sqlite3_get_autocommit) *autocommit;
    sqlite3 *database;
    sqlite3_stmt *cursor;
    struct Session *next;
};

// The safe FFI keeps this adapter loaded and calls it on the application thread.
static struct Session *sessions;
static sqlite3_int64 last_session;

static int session_control(struct Session *session, const char *sql)
{
    const struct SQLite *api = &session->api;
    int status = sql_error(api->set_authorizer(session->database, NULL, NULL));
    if (status == 0) status = sql_error(api->exec(session->database, sql, NULL, NULL, NULL));
    const int restored = sql_error(api->set_authorizer(session->database, authorizer, NULL));
    return status != 0 ? status : restored;
}

static int finish_cursor(struct Session *session)
{
    sqlite3_stmt *cursor = session->cursor;
    session->cursor = NULL;
    return sql_error(session->api.finalize(cursor));
}

static int close_session(struct Session **link)
{
    struct Session *session = *link;
    int status = finish_cursor(session);
    if (!session->autocommit(session->database)) {
        const int rolled_back = session_control(session, "ROLLBACK");
        if (status == 0) status = rolled_back;
    }
    const int closed = sql_error(session->api.close(session->database));
    if (closed != 0) return status != 0 ? status : closed;
    *link = session->next;
    dlclose(session->library);
    free(session);
    return status;
}

static int64_t open_session(struct Input *input, struct Output *output)
{
    if (output->left < 8) return -ENOSPC;
    if (input->left < 1 || input->left > PATH_LIMIT || memchr(input->next, 0, input->left) != NULL)
        return -EINVAL;
    if (last_session == INT64_MAX) return -EOVERFLOW;
    char path[PATH_LIMIT + 1];
    memcpy(path, input->next, input->left);
    path[input->left] = 0;
    struct Session *session = calloc(1, sizeof(*session));
    if (session == NULL) return -ENOMEM;
    session->library = dlopen("libsqlite3.so.0", RTLD_NOW | RTLD_LOCAL);
    int status = -ENOSYS;
    if (session->library != NULL && load_sqlite(session->library, &session->api)) {
        session->autocommit = dlsym(session->library, "sqlite3_get_autocommit");
        if (session->autocommit != NULL) {
            const struct SQLite *api = &session->api;
            status = sql_error(api->open(path, &session->database,
                SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_PRIVATECACHE, NULL));
            if (status == 0) status = sql_error(api->busy_timeout(session->database, 500));
            if (status == 0) status = sql_error(api->set_authorizer(session->database, authorizer, NULL));
        }
    }
    if (status != 0) {
        if (session->database != NULL) session->api.close(session->database);
        if (session->library != NULL) dlclose(session->library);
        free(session);
        return status;
    }
    session->id = ++last_session;
    session->next = sessions;
    sessions = session;
    for (size_t byte = 0; byte < 8; ++byte) output->next[byte] = (uint8_t)((uint64_t)session->id >> (8 * byte));
    return 8;
}

static int session_statement(struct Session *session, struct Input *input, bool query)
{
    if (session->cursor != NULL) return -EBUSY;
    const struct SQLite *api = &session->api;
    sqlite3_stmt *statement = NULL;
    int status = prepare_bound_statement(api, session->database, input, &statement);
    if (status == 0 && (input->left != 0 || (api->column_count(statement) != 0) != query)) status = -EINVAL;
    if (status == 0 && query) {
        session->cursor = statement;
        return 0;
    }
    if (status == 0) {
        const int result = api->step(statement);
        if (result != SQLITE_DONE) status = sql_error(result);
    }
    const int closed = sql_error(api->finalize(statement));
    return status != 0 ? status : closed;
}

static int64_t next_row(struct Session *session, struct Output *output)
{
    if (session->cursor == NULL) return -EBADF;
    const struct SQLite *api = &session->api;
    const int result = api->step(session->cursor);
    const size_t capacity = output->left;
    if (result == SQLITE_ROW) {
        const int status = write_row(api, session->cursor, output, 0);
        if (status == 0) return (int64_t)(capacity - output->left);
        finish_cursor(session);
        return status;
    }
    const int closed = finish_cursor(session);
    return result == SQLITE_DONE ? closed : sql_error(result);
}

static int64_t execute_session(const uint8_t *bytes, size_t length, uint8_t *target, size_t capacity)
{
    struct Input input = {bytes + 1, length - 1};
    struct Output output = {target, capacity};
    const int operation = read_byte(&input);
    if (operation == SESSION_OPEN) return open_session(&input, &output);
    sqlite3_int64 id;
    if (!read_i64(&input, &id) || id <= 0) return -EINVAL;
    struct Session **link = &sessions;
    while (*link != NULL && (*link)->id != id) link = &(*link)->next;
    struct Session *session = *link;
    if (session == NULL) return -EBADF;
    if (operation == SESSION_EXECUTE || operation == SESSION_QUERY)
        return session_statement(session, &input, operation == SESSION_QUERY);
    if (input.left != 0) return -EINVAL;
    switch (operation) {
    case SESSION_BEGIN:
        return session->cursor == NULL ? session_control(session, "BEGIN") : -EBUSY;
    case SESSION_NEXT:
        return next_row(session, &output);
    case SESSION_FINISH_CURSOR:
        return finish_cursor(session);
    case SESSION_ROLLBACK:
        return session->cursor == NULL ? session_control(session, "ROLLBACK") : -EBUSY;
    case SESSION_CLOSE:
        return close_session(link);
    default:
        return -EINVAL;
    }
}

int64_t aila_bytes_v1(const uint8_t *bytes, size_t length, uint8_t *target, size_t capacity)
{
    if (length > INPUT_LIMIT || capacity > OUTPUT_LIMIT) return -E2BIG;
    if (length != 0 && bytes[0] == SESSION_FORMAT) return execute_session(bytes, length, target, capacity);
    void *library = dlopen("libsqlite3.so.0", RTLD_NOW | RTLD_LOCAL);
    if (library == NULL) return -ENOSYS;
    struct SQLite api;
    int64_t status = -ENOSYS;
    if (load_sqlite(library, &api)) status = execute_request(&api, bytes, length, target, capacity);
    dlclose(library);
    return status;
}
