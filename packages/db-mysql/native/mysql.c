#define _POSIX_C_SOURCE 200809L
#include <mysql.h>
#include <errmsg.h>
#include <mysqld_error.h>
#include <ctype.h>
#include <strings.h>

#include "values.h"

#if defined(MARIADB_BASE_VERSION) || MYSQL_VERSION_ID < 80400
#error MySQL adapter requires the official libmysqlclient 8.4 headers or newer
#endif

struct MyReply {
    enum DbStatus status;
    unsigned int code;
    char sql_state[6];
};

struct MySession {
    struct MySession *next;
    MYSQL *connection;
    MYSQL_STMT *statement;
    struct MyColumns columns;
    int64_t id;
    int64_t statement_id;
    bool transaction;
    bool cursor;
    bool ended;
};

/* The safe FFI calls this adapter on the application thread. */
static struct MySession *sessions;
static int64_t last_session;

static struct MyReply my_error(unsigned int code, const char *state, enum DbStatus fallback)
{
    struct MyReply reply = {.status = fallback, .code = code};
    if (state != NULL && strlen(state) == 5 && strcmp(state, "00000") != 0) {
        memcpy(reply.sql_state, state, 5);
    }
    switch (code) {
    case CR_SERVER_GONE_ERROR: case CR_SERVER_LOST: case CR_SERVER_LOST_EXTENDED:
    case CR_CONNECTION_ERROR: case CR_CONN_HOST_ERROR: case CR_UNKNOWN_HOST: case CR_SSL_CONNECTION_ERROR:
        reply.status = DB_CONNECT;
        break;
    case ER_ACCESS_DENIED_ERROR: case ER_DBACCESS_DENIED_ERROR:
        reply.status = DB_AUTHENTICATION;
        break;
    case ER_LOCK_DEADLOCK: case ER_LOCK_WAIT_TIMEOUT: case ER_LOCK_NOWAIT:
        reply.status = DB_BUSY_OR_CONFLICT;
        break;
    case ER_QUERY_TIMEOUT:
        reply.status = DB_TIMEOUT;
        break;
    case ER_CHECK_CONSTRAINT_VIOLATED:
        reply.status = DB_CONSTRAINT;
        break;
    case CR_OUT_OF_MEMORY: case ER_NET_PACKET_TOO_LARGE: case CR_NET_PACKET_TOO_LARGE:
        reply.status = DB_CAPACITY;
        break;
    default:
        if (strncmp(reply.sql_state, "23", 2) == 0) reply.status = DB_CONSTRAINT;
        else if (strncmp(reply.sql_state, "22", 2) == 0 || strncmp(reply.sql_state, "42", 2) == 0) reply.status = DB_BIND_OR_TYPE;
        else if (strncmp(reply.sql_state, "28", 2) == 0) reply.status = DB_AUTHENTICATION;
        else if (strncmp(reply.sql_state, "40", 2) == 0) reply.status = DB_BUSY_OR_CONFLICT;
        else if (strncmp(reply.sql_state, "08", 2) == 0) reply.status = DB_CONNECT;
        else if (strncmp(reply.sql_state, "0A", 2) == 0) reply.status = DB_UNSUPPORTED;
        break;
    }
    return reply;
}

static struct MyReply my_connection_error(MYSQL *connection, enum DbStatus fallback)
{
    return my_error(mysql_errno(connection), mysql_sqlstate(connection), fallback);
}

static struct MyReply my_statement_error(MYSQL_STMT *statement)
{
    return my_error(mysql_stmt_errno(statement), mysql_stmt_sqlstate(statement), DB_DRIVER);
}

#include "connect.h"

static struct MyReply my_open(struct DbRequest *request, struct DbWriter *output)
{
    struct DbOpenConfig config;
    if (request->session != 0 || request->statement != 0 || !db_read_config(&request->payload, &config)) {
        return (struct MyReply){.status = DB_BIND_OR_TYPE};
    }
    if (last_session == INT64_MAX || output->left < 8) return (struct MyReply){.status = DB_CAPACITY};
    struct MySession *session = calloc(1, sizeof(*session));
    if (session == NULL) return (struct MyReply){.status = DB_CAPACITY};
    const struct MyReply reply = my_open_connection(&config, &session->connection);
    if (reply.status != DB_SUCCESS) {
        free(session);
        return reply;
    }
    session->id = ++last_session;
    session->next = sessions;
    sessions = session;
    db_write_i64(output, session->id);
    return reply;
}

static bool my_server_transaction(const struct MySession *session)
{
    return (session->connection->server_status & SERVER_STATUS_IN_TRANS) != 0;
}

static struct MyReply my_close(struct MySession **link)
{
    struct MySession *session = *link;
    *link = session->next;
    struct MyReply reply = {.status = DB_SUCCESS};
    if (session->statement != NULL && mysql_stmt_close(session->statement) != 0) {
        reply = my_connection_error(session->connection, DB_DRIVER);
    }
    /* Closing the connection also rolls back an open InnoDB transaction. */
    mysql_close(session->connection);
    my_free_columns(&session->columns);
    free(session);
    return reply;
}

static struct MyReply my_transaction(struct MySession *session, int operation)
{
    MYSQL *connection = session->connection;
    const bool live = my_server_transaction(session);
    const bool starting = operation == DB_BEGIN;
    if (starting ? session->transaction || live : !session->transaction) {
        return (struct MyReply){.status = DB_INVALID_STATE};
    }
    if (!starting && !live) {
        if (operation == DB_COMMIT) return (struct MyReply){.status = DB_INVALID_STATE};
        session->transaction = false;
        return (struct MyReply){.status = DB_SUCCESS};
    }
    int failed;
    if (starting) failed = mysql_query(connection, "START TRANSACTION");
    else if (operation == DB_COMMIT) failed = mysql_commit(connection);
    else failed = mysql_rollback(connection);
    if (failed != 0) return my_connection_error(connection, DB_DRIVER);
    session->transaction = starting;
    return (struct MyReply){.status = DB_SUCCESS};
}

static const char *my_first_word(const char *sql)
{
    for (;;) {
        while (isspace((unsigned char)*sql) || *sql == ';') ++sql;
        if (*sql == '#' || (sql[0] == '-' && sql[1] == '-' && (unsigned char)sql[2] <= ' ')) {
            while (*sql != 0 && *sql != '\r' && *sql != '\n') ++sql;
        } else if (sql[0] == '/' && sql[1] == '*') {
            /* A version comment can contain executable SQL. */
            if (sql[2] == '!') return NULL;
            const char *end = strstr(sql + 2, "*/");
            if (end == NULL) return NULL;
            sql = end + 2;
        } else {
            return sql;
        }
    }
}

static bool my_word_in(const char *first, size_t length, const char *const *words, size_t count)
{
    for (size_t index = 0; index < count; ++index) {
        if (strlen(words[index]) == length && strncasecmp(first, words[index], length) == 0) return true;
    }
    return false;
}

static enum DbStatus my_check_sql(const char *sql, bool in_transaction)
{
    const char *first = my_first_word(sql);
    if (first == NULL) return DB_UNSUPPORTED;
    size_t length = 0;
    while (isalnum((unsigned char)first[length]) || first[length] == '_') ++length;
    const char *const control[] = {
        "BEGIN", "START", "COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE", "LOCK", "UNLOCK", "XA", "SET",
    };
    if (my_word_in(first, length, control, sizeof(control) / sizeof(*control))) return DB_INVALID_STATE;
    const char *const unsupported[] = {"CALL", "LOAD", "PREPARE", "EXECUTE", "DEALLOCATE"};
    if (my_word_in(first, length, unsupported, sizeof(unsupported) / sizeof(*unsupported))) return DB_UNSUPPORTED;
    const char *const transactional[] = {
        "SELECT", "INSERT", "UPDATE", "DELETE", "REPLACE", "WITH", "SHOW", "EXPLAIN", "DESCRIBE", "DESC",
    };
    if (in_transaction && !my_word_in(first, length, transactional, sizeof(transactional) / sizeof(*transactional))) {
        return DB_UNSUPPORTED;
    }
    return DB_SUCCESS;
}

static struct MyReply my_prepare(struct MySession *session, struct DbReader *input, struct DbWriter *output)
{
    if (session->statement != NULL) return (struct MyReply){.status = DB_INVALID_STATE};
    if (session->statement_id == INT64_MAX || output->left < 8) return (struct MyReply){.status = DB_CAPACITY};
    struct DbSpan bytes;
    if (!db_read_span(input, &bytes) || input->left != 0 || bytes.length == 0) return (struct MyReply){.status = DB_BIND_OR_TYPE};
    char *sql = db_copy_c_string(bytes);
    if (sql == NULL) return (struct MyReply){.status = DB_BIND_OR_TYPE};
    struct MyReply reply = {.status = my_check_sql(sql, session->transaction)};
    MYSQL_STMT *statement = NULL;
    if (reply.status == DB_SUCCESS) {
        statement = mysql_stmt_init(session->connection);
        if (statement == NULL) reply.status = DB_CAPACITY;
        else if (mysql_stmt_prepare(statement, sql, bytes.length) != 0) reply = my_statement_error(statement);
    }
    free(sql);
    if (reply.status != DB_SUCCESS) {
        if (statement != NULL) mysql_stmt_close(statement);
        return reply;
    }
    session->statement = statement;
    db_write_i64(output, ++session->statement_id);
    return reply;
}

static struct MyReply my_release(struct MySession *session)
{
    MYSQL_STMT *statement = session->statement;
    session->statement = NULL;
    if (mysql_stmt_close(statement) != 0) return my_connection_error(session->connection, DB_DRIVER);
    return (struct MyReply){.status = DB_SUCCESS};
}

static struct MyReply my_finish(struct MySession *session)
{
    struct MyReply result = {.status = DB_SUCCESS};
    if (session->cursor) {
        session->cursor = false;
        if (mysql_stmt_free_result(session->statement) != 0) result = my_statement_error(session->statement);
        my_free_columns(&session->columns);
    }
    return result;
}

static struct MyReply my_start_cursor(struct MySession *session)
{
    MYSQL_STMT *statement = session->statement;
    session->cursor = true;
    session->ended = false;
    MYSQL_RES *metadata = mysql_stmt_result_metadata(statement);
    struct MyReply reply = {.status = DB_SUCCESS};
    if (metadata == NULL) reply = my_statement_error(statement);
    else {
        reply.status = my_read_metadata(metadata, &session->columns);
        mysql_free_result(metadata);
        if (reply.status == DB_SUCCESS && mysql_stmt_bind_result(statement, session->columns.bindings) != 0) {
            reply = my_statement_error(statement);
        }
    }
    if (reply.status != DB_SUCCESS) {
        const struct MyReply cleanup = my_finish(session);
        if (cleanup.status != DB_SUCCESS) return cleanup;
    }
    return reply;
}

static struct MyReply my_execute(struct MySession *session, struct DbReader *input, struct DbWriter *output, bool query)
{
    MYSQL_STMT *statement = session->statement;
    if ((mysql_stmt_field_count(statement) != 0) != query) return (struct MyReply){.status = DB_BIND_OR_TYPE};
    if (query && db_read_byte(input) != DB_STREAMED) return (struct MyReply){.status = DB_UNSUPPORTED};
    if (!query && output->left < 8) return (struct MyReply){.status = DB_CAPACITY};
    struct MyParameters parameters = {0};
    struct MyReply reply = {.status = my_read_parameters(input, statement, &parameters)};
    if (reply.status == DB_SUCCESS) {
        if ((parameters.bindings != NULL && mysql_stmt_bind_param(statement, parameters.bindings) != 0) ||
            mysql_stmt_execute(statement) != 0) reply = my_statement_error(statement);
    }
    my_free_parameters(&parameters);
    if (reply.status != DB_SUCCESS) return reply;
    if (query) return my_start_cursor(session);
    const uint64_t count = mysql_stmt_affected_rows(statement);
    if (count > INT64_MAX) return (struct MyReply){.status = DB_BIND_OR_TYPE};
    db_write_i64(output, (int64_t)count);
    return reply;
}

static struct MyReply my_next(struct MySession *session, struct DbWriter *output)
{
    if (!session->cursor) return (struct MyReply){.status = DB_INVALID_STATE};
    if (session->ended) return (struct MyReply){.status = DB_SUCCESS};
    const int fetched = mysql_stmt_fetch(session->statement);
    if (fetched == MYSQL_NO_DATA) {
        session->ended = true;
        return (struct MyReply){.status = DB_SUCCESS};
    }
    if (fetched != 0 && fetched != MYSQL_DATA_TRUNCATED) {
        session->ended = true;
        return my_statement_error(session->statement);
    }
    const enum DbStatus status = my_write_row(session->statement, &session->columns, output);
    if (status != DB_SUCCESS) session->ended = true;
    if (status == DB_DRIVER) return my_statement_error(session->statement);
    return (struct MyReply){.status = status};
}

static struct MyReply my_dispatch(struct DbRequest *request, struct DbWriter *output)
{
    const int operation = request->operation;
    if (operation == DB_OPEN) return my_open(request, output);
    if (operation != DB_PREPARE && operation != DB_EXECUTE && operation != DB_QUERY && request->payload.left != 0) {
        return (struct MyReply){.status = DB_BIND_OR_TYPE};
    }
    struct MySession **link = &sessions;
    while (*link != NULL && (*link)->id != request->session) link = &(*link)->next;
    struct MySession *session = *link;
    if (session == NULL) return (struct MyReply){.status = DB_CLOSED};
    if (operation >= DB_RELEASE) {
        if (session->statement == NULL || request->statement != session->statement_id) return (struct MyReply){.status = DB_CLOSED};
    } else if (request->statement != 0) {
        return (struct MyReply){.status = DB_BIND_OR_TYPE};
    }
    if (operation == DB_CLOSE) return my_close(link);
    if (session->cursor && operation != DB_NEXT && operation != DB_FINISH) return (struct MyReply){.status = DB_INVALID_STATE};
    if (session->statement != NULL && operation >= DB_BEGIN && operation <= DB_ROLLBACK) {
        return (struct MyReply){.status = DB_INVALID_STATE};
    }
    if ((operation == DB_PREPARE || operation == DB_EXECUTE || operation == DB_QUERY) &&
        session->transaction && !my_server_transaction(session)) return (struct MyReply){.status = DB_INVALID_STATE};
    switch (operation) {
    case DB_BEGIN: case DB_COMMIT: case DB_ROLLBACK: return my_transaction(session, operation);
    case DB_PREPARE: return my_prepare(session, &request->payload, output);
    case DB_RELEASE: return my_release(session);
    case DB_EXECUTE: case DB_QUERY: return my_execute(session, &request->payload, output, operation == DB_QUERY);
    case DB_NEXT: return my_next(session, output);
    case DB_FINISH: return my_finish(session);
    default: return (struct MyReply){.status = DB_BIND_OR_TYPE};
    }
}

int64_t aila_bytes_v1(const uint8_t *input, size_t size, uint8_t *target, size_t capacity)
{
    struct DbWriter output = {target, capacity};
    if (!db_write_byte(&output, DB_SUCCESS)) return -ENOSPC;
    struct DbRequest request;
    struct MyReply reply = {.status = DB_BIND_OR_TYPE};
    if (db_read_request(input, size, &request)) reply = my_dispatch(&request, &output);
    if (reply.status != DB_SUCCESS) {
        output = (struct DbWriter){target, capacity};
        const char *state = reply.sql_state[0] == 0 ? NULL : reply.sql_state;
        if (!db_write_error(&output, reply.status, reply.code != 0, reply.code, state)) return -ENOSPC;
    }
    return (int64_t)(capacity - output.left);
}
