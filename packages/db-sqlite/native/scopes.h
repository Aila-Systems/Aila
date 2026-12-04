#include "../../db-native/native/wire.h"

#include <limits.h>
#include <math.h>
#include <strings.h>

struct SQLiteScopedApi {
    __typeof__(sqlite3_close_v2) *close;
    __typeof__(sqlite3_get_autocommit) *autocommit;
    __typeof__(sqlite3_extended_result_codes) *extended_results;
    __typeof__(sqlite3_bind_double) *bind_float;
    __typeof__(sqlite3_bind_blob64) *bind_blob;
    __typeof__(sqlite3_bind_text64) *bind_text;
    __typeof__(sqlite3_reset) *reset;
    __typeof__(sqlite3_clear_bindings) *clear_bindings;
    __typeof__(sqlite3_changes64) *changes;
    __typeof__(sqlite3_column_double) *column_float;
    __typeof__(sqlite3_column_blob) *column_blob;
    __typeof__(sqlite3_column_decltype) *column_decltype;
};

struct SQLiteScope {
    struct SQLiteScope *next;
    int64_t id;
    int64_t statement_id;
    void *library;
    struct SQLite api;
    struct SQLiteScopedApi scoped;
    sqlite3 *database;
    sqlite3_stmt *statement;
    enum DbStatus denied;
    bool controls_transaction;
    bool transaction;
    bool cursor;
    bool cursor_done;
    bool changes_rows;
    bool changes_schema;
};

struct SQLiteReply {
    enum DbStatus status;
    int code;
};

/* The safe FFI calls this adapter on the application thread. */
static struct SQLiteScope *open_scopes;
static int64_t last_scope;

static bool load_scoped_sqlite(void *library, struct SQLiteScopedApi *api)
{
#define LOAD(field, symbol) do { \
    api->field = dlsym(library, #symbol); \
    if (api->field == NULL) return false; \
} while (0)
    LOAD(close, sqlite3_close_v2);
    LOAD(autocommit, sqlite3_get_autocommit);
    LOAD(extended_results, sqlite3_extended_result_codes);
    LOAD(bind_float, sqlite3_bind_double);
    LOAD(bind_blob, sqlite3_bind_blob64);
    LOAD(bind_text, sqlite3_bind_text64);
    LOAD(reset, sqlite3_reset);
    LOAD(clear_bindings, sqlite3_clear_bindings);
    LOAD(changes, sqlite3_changes64);
    LOAD(column_float, sqlite3_column_double);
    LOAD(column_blob, sqlite3_column_blob);
    LOAD(column_decltype, sqlite3_column_decltype);
#undef LOAD
    return true;
}

static struct SQLiteReply scoped_sql_error(int code, enum DbStatus fallback)
{
    enum DbStatus status = fallback;
    switch (code & 255) {
    case SQLITE_OK: status = DB_SUCCESS; break;
    case SQLITE_BUSY:
    case SQLITE_LOCKED: status = DB_BUSY_OR_CONFLICT; break;
    case SQLITE_CONSTRAINT: status = DB_CONSTRAINT; break;
    case SQLITE_RANGE:
    case SQLITE_MISMATCH: status = DB_BIND_OR_TYPE; break;
    case SQLITE_NOMEM:
    case SQLITE_FULL:
    case SQLITE_TOOBIG: status = DB_CAPACITY; break;
    }
    return (struct SQLiteReply){status, code};
}

static int scoped_authorizer(void *context, int action, const char *first, const char *second,
                             const char *database, const char *trigger)
{
    (void)first; (void)second; (void)database; (void)trigger;
    struct SQLiteScope *scope = context;
    switch (action) {
    case SQLITE_TRANSACTION:
    case SQLITE_SAVEPOINT:
        if (scope->controls_transaction) return SQLITE_OK;
        scope->denied = DB_INVALID_STATE;
        return SQLITE_DENY;
    case SQLITE_ATTACH:
    case SQLITE_DETACH:
    case SQLITE_PRAGMA:
        scope->denied = DB_UNSUPPORTED;
        return SQLITE_DENY;
    case SQLITE_INSERT: case SQLITE_UPDATE: case SQLITE_DELETE:
        scope->changes_rows = true;
        return SQLITE_OK;
    case SQLITE_CREATE_INDEX: case SQLITE_CREATE_TABLE: case SQLITE_CREATE_TEMP_INDEX: case SQLITE_CREATE_TEMP_TABLE:
    case SQLITE_CREATE_TEMP_TRIGGER: case SQLITE_CREATE_TEMP_VIEW: case SQLITE_CREATE_TRIGGER: case SQLITE_CREATE_VIEW:
    case SQLITE_DROP_INDEX: case SQLITE_DROP_TABLE: case SQLITE_DROP_TEMP_INDEX: case SQLITE_DROP_TEMP_TABLE:
    case SQLITE_DROP_TEMP_TRIGGER: case SQLITE_DROP_TEMP_VIEW: case SQLITE_DROP_TRIGGER: case SQLITE_DROP_VIEW:
    case SQLITE_ALTER_TABLE: case SQLITE_REINDEX: case SQLITE_ANALYZE: case SQLITE_CREATE_VTABLE: case SQLITE_DROP_VTABLE:
        scope->changes_schema = true;
        return SQLITE_OK;
    default:
        return SQLITE_OK;
    }
}

static struct SQLiteReply scoped_step_error(struct SQLiteScope *scope, int code, enum DbStatus fallback)
{
    if ((code & 255) == SQLITE_AUTH && scope->denied != DB_SUCCESS) {
        return (struct SQLiteReply){scope->denied, code};
    }
    if ((code & 255) == SQLITE_ERROR) return scoped_sql_error(code, DB_BIND_OR_TYPE);
    return scoped_sql_error(code, fallback);
}

static int verify_foreign_keys(void *context, int columns, char **values, char **names)
{
    (void)names;
    bool *enabled = context;
    *enabled = columns == 1 && values[0] != NULL && strcmp(values[0], "1") == 0;
    return 0;
}

static struct SQLiteReply scoped_open(struct DbRequest *request, struct DbWriter *output)
{
    struct DbOpenConfig config;
    if (!db_read_config(&request->payload, &config) || request->session != 0 || request->statement != 0) {
        return (struct SQLiteReply){.status = DB_BIND_OR_TYPE};
    }
    if (config.transport != DB_LOCAL || config.connect_timeout_ms != 0 || config.query_timeout_ms != 0) {
        return (struct SQLiteReply){.status = DB_UNSUPPORTED};
    }
    if (config.port != 0 || config.host.length != 0 || config.user.length != 0 || config.password.length != 0 ||
        config.root_certificate.length != 0 || config.database.length == 0 || config.database.length > PATH_LIMIT ||
        memchr(config.database.data, 0, config.database.length) != NULL) {
        return (struct SQLiteReply){.status = DB_BIND_OR_TYPE};
    }
    if (last_scope == INT64_MAX || output->left < 8) return (struct SQLiteReply){.status = DB_CAPACITY};
    char path[PATH_LIMIT + 1];
    memcpy(path, config.database.data, config.database.length);
    path[config.database.length] = 0;

    struct SQLiteScope *scope = calloc(1, sizeof(*scope));
    if (scope == NULL) return (struct SQLiteReply){.status = DB_CAPACITY};
    scope->library = dlopen("libsqlite3.so.0", RTLD_NOW | RTLD_LOCAL);
    struct SQLiteReply reply = {.status = DB_CONNECT};
    if (scope->library != NULL && load_sqlite(scope->library, &scope->api) && load_scoped_sqlite(scope->library, &scope->scoped)) {
        const struct SQLite *api = &scope->api;
        const int flags = SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_PRIVATECACHE;
        int code = api->open(path, &scope->database, flags, NULL);
        if (code == SQLITE_OK) code = scope->scoped.extended_results(scope->database, 1);
        if (code == SQLITE_OK) code = api->busy_timeout(scope->database, 500);
        if (code == SQLITE_OK) code = api->exec(scope->database, "PRAGMA foreign_keys = ON", NULL, NULL, NULL);
        bool foreign_keys = false;
        if (code == SQLITE_OK) {
            code = api->exec(scope->database, "PRAGMA foreign_keys", verify_foreign_keys, &foreign_keys, NULL);
        }
        if (code == SQLITE_OK && !foreign_keys) code = SQLITE_ERROR;
        if (code == SQLITE_OK) code = api->set_authorizer(scope->database, scoped_authorizer, scope);
        reply = scoped_sql_error(code, DB_CONNECT);
    }
    if (reply.status != DB_SUCCESS) {
        if (scope->database != NULL) scope->api.close(scope->database);
        if (scope->library != NULL) dlclose(scope->library);
        free(scope);
        return reply;
    }
    scope->id = ++last_scope;
    scope->next = open_scopes;
    open_scopes = scope;
    db_write_i64(output, scope->id);
    return reply;
}

static struct SQLiteReply scoped_transaction(struct SQLiteScope *scope, int operation)
{
    const bool autocommit = scope->scoped.autocommit(scope->database) != 0;
    if (operation == DB_BEGIN ? scope->transaction || !autocommit : !scope->transaction) {
        return (struct SQLiteReply){.status = DB_INVALID_STATE};
    }
    if (operation == DB_COMMIT && autocommit) return (struct SQLiteReply){.status = DB_INVALID_STATE};
    if (operation == DB_ROLLBACK && autocommit) {
        scope->transaction = false;
        return (struct SQLiteReply){.status = DB_SUCCESS};
    }
    const char *sql = operation == DB_BEGIN ? "BEGIN" : operation == DB_COMMIT ? "COMMIT" : "ROLLBACK";
    scope->controls_transaction = true;
    const int code = scope->api.exec(scope->database, sql, NULL, NULL, NULL);
    scope->controls_transaction = false;
    if (code == SQLITE_OK) scope->transaction = operation == DB_BEGIN;
    return scoped_sql_error(code, DB_DRIVER);
}

static struct SQLiteReply scoped_close(struct SQLiteScope **link)
{
    struct SQLiteScope *scope = *link;
    struct SQLiteReply result = scoped_sql_error(scope->api.finalize(scope->statement), DB_DRIVER);
    scope->statement = NULL;
    scope->cursor = false;
    if (!scope->scoped.autocommit(scope->database)) {
        scope->transaction = true;
        const struct SQLiteReply rolled_back = scoped_transaction(scope, DB_ROLLBACK);
        if (result.status == DB_SUCCESS) result = rolled_back;
    }
    const int closed = scope->scoped.close(scope->database);
    if (closed != SQLITE_OK) return result.status == DB_SUCCESS ? scoped_sql_error(closed, DB_DRIVER) : result;
    *link = scope->next;
    dlclose(scope->library);
    free(scope);
    return result;
}

static struct SQLiteReply scoped_prepare(struct SQLiteScope *scope, struct DbReader *input, struct DbWriter *output)
{
    if (scope->statement != NULL) return (struct SQLiteReply){.status = DB_INVALID_STATE};
    if (scope->statement_id == INT64_MAX || output->left < 8) return (struct SQLiteReply){.status = DB_CAPACITY};
    struct DbSpan sql;
    if (!db_read_span(input, &sql) || input->left != 0 || sql.length == 0 || sql.length > INT_MAX ||
        memchr(sql.data, 0, sql.length) != NULL) {
        return (struct SQLiteReply){.status = DB_BIND_OR_TYPE};
    }
    const char *tail = NULL;
    const char *start = (const char *)sql.data;
    sqlite3_stmt *statement = NULL;
    scope->denied = DB_SUCCESS;
    scope->changes_rows = false;
    scope->changes_schema = false;
    int code = scope->api.prepare(scope->database, start, (int)sql.length, &statement, &tail);
    if (code != SQLITE_OK) {
        scope->api.finalize(statement);
        return scoped_step_error(scope, code, DB_BIND_OR_TYPE);
    }
    const char *end = start + sql.length;
    bool single = statement != NULL;
    if (single && !sql_space(tail, end)) {
        sqlite3_stmt *extra = NULL;
        const int trailing = scope->api.prepare(scope->database, tail, (int)(end - tail), &extra, NULL);
        single = trailing == SQLITE_OK && extra == NULL;
        scope->api.finalize(extra);
    }
    if (!single) {
        scope->api.finalize(statement);
        return (struct SQLiteReply){.status = DB_BIND_OR_TYPE};
    }
    scope->statement = statement;
    db_write_i64(output, ++scope->statement_id);
    return (struct SQLiteReply){.status = DB_SUCCESS};
}

static struct SQLiteReply scoped_bind(struct SQLiteScope *scope, struct DbReader *input)
{
    sqlite3_stmt *statement = scope->statement;
    uint32_t count;
    if (!db_read_u32(input, &count) || count != (uint32_t)scope->api.parameter_count(statement)) {
        return (struct SQLiteReply){.status = DB_BIND_OR_TYPE};
    }
    int code = scope->scoped.clear_bindings(statement);
    if (code != SQLITE_OK) return scoped_sql_error(code, DB_DRIVER);
    for (uint32_t index = 0; index < count; ++index) {
        const int number = (int)index + 1;
        struct DbCell value;
        if (!db_read_value(input, &value)) return (struct SQLiteReply){.status = DB_BIND_OR_TYPE};
        switch (value.kind) {
        case DB_NULL: code = scope->api.bind_null(statement, number); break;
        case DB_BOOL:
        case DB_INTEGER: code = scope->api.bind_int(statement, number, value.integer); break;
        case DB_FLOAT:
            if (isnan(value.number)) return (struct SQLiteReply){.status = DB_BIND_OR_TYPE};
            code = scope->scoped.bind_float(statement, number, value.number);
            break;
        case DB_TEXT:
            code = scope->scoped.bind_text(statement, number, (const char *)value.data.data,
                                           value.data.length, SQLITE_TRANSIENT, SQLITE_UTF8);
            break;
        case DB_BYTES:
            code = scope->scoped.bind_blob(statement, number, value.data.data, value.data.length, SQLITE_TRANSIENT);
            break;
        default: return (struct SQLiteReply){.status = DB_BIND_OR_TYPE};
        }
        if (code != SQLITE_OK) return scoped_sql_error(code, DB_BIND_OR_TYPE);
    }
    return (struct SQLiteReply){.status = input->left == 0 ? DB_SUCCESS : DB_BIND_OR_TYPE};
}

static struct SQLiteReply scoped_start(struct SQLiteScope *scope, struct DbReader *input,
                                       struct DbWriter *output, bool query)
{
    const bool has_columns = scope->api.column_count(scope->statement) != 0;
    if (has_columns != query) return (struct SQLiteReply){.status = DB_BIND_OR_TYPE};
    if (query && db_read_byte(input) != DB_STREAMED) return (struct SQLiteReply){.status = DB_UNSUPPORTED};
    if (!query && output->left < 8) return (struct SQLiteReply){.status = DB_CAPACITY};
    const struct SQLiteReply bound = scoped_bind(scope, input);
    if (bound.status != DB_SUCCESS) return bound;
    if (query) {
        scope->cursor = true;
        scope->cursor_done = false;
        return (struct SQLiteReply){.status = DB_SUCCESS};
    }
    scope->denied = DB_SUCCESS;
    const int code = scope->api.step(scope->statement);
    scope->scoped.reset(scope->statement);
    if (code != SQLITE_DONE) return scoped_step_error(scope, code, DB_DRIVER);
    const bool dml = scope->changes_rows && !scope->changes_schema;
    db_write_i64(output, dml ? scope->scoped.changes(scope->database) : 0);
    return (struct SQLiteReply){.status = DB_SUCCESS};
}

static struct SQLiteReply scoped_column(struct SQLiteScope *scope, struct DbWriter *output, int column)
{
    sqlite3_stmt *statement = scope->statement;
    struct DbCell value;
    switch (scope->api.column_type(statement, column)) {
    case SQLITE_NULL: value.kind = DB_NULL; break;
    case SQLITE_INTEGER: {
        value.kind = DB_INTEGER;
        value.integer = scope->api.column_int(statement, column);
        const char *type = scope->scoped.column_decltype(statement, column);
        if (type != NULL && (strcasecmp(type, "BOOLEAN") == 0 || strcasecmp(type, "BOOL") == 0)) {
            if (value.integer != 0 && value.integer != 1) return (struct SQLiteReply){.status = DB_BIND_OR_TYPE};
            value.kind = DB_BOOL;
        }
        break;
    }
    case SQLITE_FLOAT:
        value.kind = DB_FLOAT;
        value.number = scope->scoped.column_float(statement, column);
        break;
    case SQLITE_TEXT:
        value.kind = DB_TEXT;
        value.data.data = scope->api.column_text(statement, column);
        if (value.data.data == NULL) return scoped_sql_error(SQLITE_NOMEM, DB_CAPACITY);
        value.data.length = (uint32_t)scope->api.column_bytes(statement, column);
        break;
    case SQLITE_BLOB:
        value.kind = DB_BYTES;
        value.data.data = scope->scoped.column_blob(statement, column);
        value.data.length = (uint32_t)scope->api.column_bytes(statement, column);
        if (value.data.data == NULL && value.data.length != 0) return scoped_sql_error(SQLITE_NOMEM, DB_CAPACITY);
        break;
    default: return (struct SQLiteReply){.status = DB_BIND_OR_TYPE};
    }
    return (struct SQLiteReply){.status = db_write_value(output, &value) ? DB_SUCCESS : DB_CAPACITY};
}

static struct SQLiteReply scoped_next(struct SQLiteScope *scope, struct DbWriter *output)
{
    if (!scope->cursor) return (struct SQLiteReply){.status = DB_INVALID_STATE};
    if (scope->cursor_done) return (struct SQLiteReply){.status = DB_SUCCESS};
    scope->denied = DB_SUCCESS;
    const int code = scope->api.step(scope->statement);
    if (code != SQLITE_ROW) {
        scope->cursor_done = true;
        if (code == SQLITE_DONE) return (struct SQLiteReply){.status = DB_SUCCESS};
        return scoped_step_error(scope, code, DB_DRIVER);
    }
    const int columns = scope->api.column_count(scope->statement);
    struct SQLiteReply reply = {.status = DB_CAPACITY};
    if (db_write_u32(output, (uint32_t)columns)) {
        for (int column = 0; column < columns; ++column) {
            reply = scoped_column(scope, output, column);
            if (reply.status != DB_SUCCESS) break;
        }
    }
    if (reply.status != DB_SUCCESS) scope->cursor_done = true;
    return reply;
}

static struct SQLiteReply scoped_dispatch(struct DbRequest *request, struct DbWriter *output)
{
    const int operation = request->operation;
    if (operation == DB_OPEN) return scoped_open(request, output);
    if (operation != DB_PREPARE && operation != DB_EXECUTE && operation != DB_QUERY && request->payload.left != 0) {
        return (struct SQLiteReply){.status = DB_BIND_OR_TYPE};
    }
    struct SQLiteScope **link = &open_scopes;
    while (*link != NULL && (*link)->id != request->session) link = &(*link)->next;
    struct SQLiteScope *scope = *link;
    if (scope == NULL) return (struct SQLiteReply){.status = DB_CLOSED};
    if (operation >= DB_RELEASE) {
        if (scope->statement == NULL || request->statement != scope->statement_id) {
            return (struct SQLiteReply){.status = DB_CLOSED};
        }
    } else if (request->statement != 0) {
        return (struct SQLiteReply){.status = DB_BIND_OR_TYPE};
    }
    if (operation == DB_CLOSE) return scoped_close(link);
    if (scope->cursor && operation != DB_NEXT && operation != DB_FINISH) {
        return (struct SQLiteReply){.status = DB_INVALID_STATE};
    }
    if (scope->statement != NULL && operation >= DB_BEGIN && operation <= DB_ROLLBACK) {
        return (struct SQLiteReply){.status = DB_INVALID_STATE};
    }
    const bool broken_transaction = scope->transaction && scope->scoped.autocommit(scope->database);
    if (broken_transaction && (operation == DB_PREPARE || operation == DB_EXECUTE || operation == DB_QUERY)) {
        return (struct SQLiteReply){.status = DB_INVALID_STATE};
    }
    switch (operation) {
    case DB_BEGIN:
    case DB_COMMIT:
    case DB_ROLLBACK:
        return scoped_transaction(scope, operation);
    case DB_PREPARE:
        return scoped_prepare(scope, &request->payload, output);
    case DB_RELEASE: {
        const int result = scope->api.finalize(scope->statement);
        scope->statement = NULL;
        return scoped_sql_error(result, DB_DRIVER);
    }
    case DB_EXECUTE:
    case DB_QUERY:
        return scoped_start(scope, &request->payload, output, operation == DB_QUERY);
    case DB_NEXT:
        return scoped_next(scope, output);
    case DB_FINISH:
        if (!scope->cursor) return (struct SQLiteReply){.status = DB_SUCCESS};
        scope->cursor = false;
        scope->scoped.reset(scope->statement);
        return scoped_sql_error(scope->scoped.clear_bindings(scope->statement), DB_DRIVER);
    default:
        return (struct SQLiteReply){.status = DB_BIND_OR_TYPE};
    }
}

static int64_t execute_scoped_request(const uint8_t *input, size_t size, uint8_t *target, size_t capacity)
{
    struct DbWriter output = {target, capacity};
    if (!db_write_byte(&output, DB_SUCCESS)) return -ENOSPC;
    struct DbRequest request;
    struct SQLiteReply reply = {.status = DB_BIND_OR_TYPE};
    if (db_read_request(input, size, &request)) reply = scoped_dispatch(&request, &output);
    if (reply.status != DB_SUCCESS) {
        output = (struct DbWriter){target, capacity};
        if (!db_write_error(&output, reply.status, reply.code != SQLITE_OK, reply.code, NULL)) return -ENOSPC;
    }
    return (int64_t)(capacity - output.left);
}
