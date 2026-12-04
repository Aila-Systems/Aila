#define _POSIX_C_SOURCE 200809L
#include <libpq-fe.h>
#include <ctype.h>
#include <strings.h>

#include "values.h"
#include "connect.h"

struct PgReply {
    enum DbStatus status;
    char sql_state[6];
};

struct PgSession {
    struct PgSession *next;
    PGconn *connection;
    PGresult *metadata;
    int64_t id;
    int64_t statement;
    bool transaction;
    bool cursor;
    bool drained;
};

/* The safe FFI calls this adapter on the application thread. */
static struct PgSession *sessions;
static int64_t last_session;
static const char statement_name[] = "aila_statement";

static void discard_notice(void *context, const char *message)
{
    (void)context; (void)message;
}

static struct PgReply pg_error(PGconn *connection, const PGresult *result)
{
    const bool lost = PQstatus(connection) != CONNECTION_OK;
    struct PgReply failure = {.status = lost ? DB_CONNECT : DB_DRIVER};
    const char *state = result == NULL ? NULL : PQresultErrorField(result, PG_DIAG_SQLSTATE);
    if (state == NULL || strlen(state) != 5) return failure;
    memcpy(failure.sql_state, state, 5);
    if (lost) return failure;
    if (strncmp(state, "08", 2) == 0 || strcmp(state, "57P01") == 0 ||
        strcmp(state, "57P02") == 0 || strcmp(state, "57P03") == 0) failure.status = DB_CONNECT;
    else if (strncmp(state, "23", 2) == 0) failure.status = DB_CONSTRAINT;
    else if (strncmp(state, "22", 2) == 0 || strncmp(state, "42", 2) == 0) failure.status = DB_BIND_OR_TYPE;
    else if (strncmp(state, "28", 2) == 0) failure.status = DB_AUTHENTICATION;
    else if (strncmp(state, "25", 2) == 0 || strcmp(state, "26000") == 0) failure.status = DB_INVALID_STATE;
    else if (strcmp(state, "57014") == 0) failure.status = DB_TIMEOUT;
    else if (strncmp(state, "40", 2) == 0 || strcmp(state, "55P03") == 0) failure.status = DB_BUSY_OR_CONFLICT;
    else if (strncmp(state, "0A", 2) == 0) failure.status = DB_UNSUPPORTED;
    else if (strncmp(state, "53", 2) == 0 || strncmp(state, "54", 2) == 0) failure.status = DB_CAPACITY;
    return failure;
}

static struct PgReply pg_open(struct DbRequest *request, struct DbWriter *output)
{
    struct DbOpenConfig config;
    if (request->session != 0 || request->statement != 0 || !db_read_config(&request->payload, &config)) {
        return (struct PgReply){.status = DB_BIND_OR_TYPE};
    }
    if (last_session == INT64_MAX || output->left < 8) return (struct PgReply){.status = DB_CAPACITY};
    if (PQlibVersion() < 170000) return (struct PgReply){.status = DB_UNSUPPORTED};
    struct PgSession *session = calloc(1, sizeof(*session));
    if (session == NULL) return (struct PgReply){.status = DB_CAPACITY};
    const enum DbStatus status = pg_open_connection(&config, &session->connection);
    if (status != DB_SUCCESS) {
        free(session);
        return (struct PgReply){.status = status};
    }
    PQsetNoticeProcessor(session->connection, discard_notice, NULL);
    session->id = ++last_session;
    session->next = sessions;
    sessions = session;
    db_write_i64(output, session->id);
    return (struct PgReply){.status = DB_SUCCESS};
}

static struct PgReply pg_close(struct PgSession **link)
{
    struct PgSession *session = *link;
    *link = session->next;
    PQclear(session->metadata);
    PQfinish(session->connection);
    free(session);
    return (struct PgReply){.status = DB_SUCCESS};
}

static struct PgReply pg_transaction(struct PgSession *session, int operation)
{
    PGconn *connection = session->connection;
    const PGTransactionStatusType state = PQtransactionStatus(connection);
    if (state == PQTRANS_UNKNOWN) return (struct PgReply){.status = DB_CONNECT};
    const bool starting = operation == DB_BEGIN;
    if (starting ? session->transaction || state != PQTRANS_IDLE : !session->transaction) {
        return (struct PgReply){.status = DB_INVALID_STATE};
    }
    if (operation == DB_COMMIT && state != PQTRANS_INTRANS) return (struct PgReply){.status = DB_INVALID_STATE};
    if (operation == DB_ROLLBACK && state == PQTRANS_IDLE) {
        session->transaction = false;
        return (struct PgReply){.status = DB_SUCCESS};
    }
    const char *sql = starting ? "BEGIN" : operation == DB_COMMIT ? "COMMIT" : "ROLLBACK";
    PGresult *result = PQexec(connection, sql);
    struct PgReply reply = {.status = DB_SUCCESS};
    if (PQresultStatus(result) != PGRES_COMMAND_OK) reply = pg_error(connection, result);
    else if (strcmp(PQcmdStatus(result), sql) != 0) {
        session->transaction = PQtransactionStatus(connection) != PQTRANS_IDLE;
        reply.status = DB_INVALID_STATE;
    } else {
        session->transaction = starting;
    }
    PQclear(result);
    return reply;
}

static const char *pg_sql_token(const char *sql)
{
    while (*sql != 0) {
        if (isspace((unsigned char)*sql) || *sql == ';') ++sql;
        else if (sql[0] == '-' && sql[1] == '-') {
            sql += 2;
            while (*sql != 0 && *sql != '\r' && *sql != '\n') ++sql;
        } else if (sql[0] == '/' && sql[1] == '*') {
            size_t depth = 1;
            sql += 2;
            while (*sql != 0 && depth != 0) {
                if (sql[0] == '/' && sql[1] == '*') { ++depth; sql += 2; }
                else if (sql[0] == '*' && sql[1] == '/') { --depth; sql += 2; }
                else ++sql;
            }
        } else break;
    }
    return sql;
}

static enum DbStatus pg_check_sql(const char *sql)
{
    const char *first = pg_sql_token(sql);
    size_t length = 0;
    while (isalnum((unsigned char)first[length]) || first[length] == '_') ++length;
    const char *transaction[] = {
        "BEGIN", "START", "COMMIT", "END", "ROLLBACK", "ABORT", "SAVEPOINT", "RELEASE", "PREPARE", "DEALLOCATE",
    };
    for (size_t index = 0; index < sizeof(transaction) / sizeof(*transaction); ++index) {
        if (strlen(transaction[index]) == length && strncasecmp(first, transaction[index], length) == 0) {
            return DB_INVALID_STATE;
        }
    }
    if (length == 4 && strncasecmp(first, "COPY", length) == 0) return DB_UNSUPPORTED;
    return DB_SUCCESS;
}

static struct PgReply pg_release(struct PgSession *session)
{
    PQclear(session->metadata);
    session->metadata = NULL;
    PGconn *connection = session->connection;
    if (PQstatus(connection) != CONNECTION_OK) return (struct PgReply){.status = DB_CONNECT};
    PGresult *result = PQclosePrepared(connection, statement_name);
    struct PgReply reply = {.status = DB_SUCCESS};
    if (PQresultStatus(result) != PGRES_COMMAND_OK) reply = pg_error(connection, result);
    PQclear(result);
    return reply;
}

static struct PgReply pg_prepare(struct PgSession *session, struct DbReader *input, struct DbWriter *output)
{
    if (session->metadata != NULL) return (struct PgReply){.status = DB_INVALID_STATE};
    if (session->statement == INT64_MAX || output->left < 8) return (struct PgReply){.status = DB_CAPACITY};
    struct DbSpan bytes;
    if (!db_read_span(input, &bytes) || input->left != 0 || bytes.length == 0) return (struct PgReply){.status = DB_BIND_OR_TYPE};
    char *sql = db_copy_c_string(bytes);
    if (sql == NULL) return (struct PgReply){.status = DB_BIND_OR_TYPE};
    const enum DbStatus valid = pg_check_sql(sql);
    if (valid != DB_SUCCESS) {
        free(sql);
        return (struct PgReply){.status = valid};
    }
    PGconn *connection = session->connection;
    PGresult *prepared = PQprepare(connection, statement_name, sql, 0, NULL);
    free(sql);
    if (PQresultStatus(prepared) != PGRES_COMMAND_OK) {
        const struct PgReply failure = pg_error(connection, prepared);
        PQclear(prepared);
        return failure;
    }
    PQclear(prepared);
    PGresult *metadata = PQdescribePrepared(connection, statement_name);
    if (PQresultStatus(metadata) != PGRES_COMMAND_OK) {
        const struct PgReply failure = pg_error(connection, metadata);
        PQclear(metadata);
        pg_release(session);
        return failure;
    }
    session->metadata = metadata;
    db_write_i64(output, ++session->statement);
    return (struct PgReply){.status = DB_SUCCESS};
}

static struct PgReply pg_drain(struct PgSession *session)
{
    struct PgReply reply = {.status = DB_SUCCESS};
    PGresult *result;
    while ((result = PQgetResult(session->connection)) != NULL) {
        const ExecStatusType state = PQresultStatus(result);
        if (reply.status == DB_SUCCESS && state != PGRES_SINGLE_TUPLE && state != PGRES_TUPLES_OK) {
            reply = pg_error(session->connection, result);
        }
        PQclear(result);
    }
    session->drained = true;
    if (reply.status == DB_SUCCESS && PQstatus(session->connection) != CONNECTION_OK) reply.status = DB_CONNECT;
    return reply;
}

static struct PgReply pg_execute(struct PgSession *session, struct DbReader *input, struct DbWriter *output, bool query)
{
    PGresult *metadata = session->metadata;
    if ((PQnfields(metadata) > 0) != query) return (struct PgReply){.status = DB_BIND_OR_TYPE};
    if (query && db_read_byte(input) != DB_STREAMED) return (struct PgReply){.status = DB_UNSUPPORTED};
    if (!query && output->left < 8) return (struct PgReply){.status = DB_CAPACITY};
    struct PgParameters parameters = {0};
    struct PgReply reply = {.status = pg_bind(input, metadata, &parameters)};
    if (reply.status != DB_SUCCESS) {
        pg_free_parameters(&parameters);
        return reply;
    }
    const int count = PQnparams(metadata);
    PGconn *connection = session->connection;
    if (query) {
        const int sent = PQsendQueryPrepared(connection, statement_name, count,
                                             parameters.values, parameters.lengths, parameters.formats, 1);
        if (!sent) reply = pg_error(connection, NULL);
        else if (!PQsetSingleRowMode(connection)) { pg_drain(session); reply.status = DB_DRIVER; }
        else { session->cursor = true; session->drained = false; }
    } else {
        PGresult *result = PQexecPrepared(connection, statement_name, count,
                                          parameters.values, parameters.lengths, parameters.formats, 1);
        if (PQresultStatus(result) == PGRES_COMMAND_OK) {
            const char *affected = PQcmdTuples(result);
            char *end = NULL;
            errno = 0;
            const intmax_t rows = strtoimax(affected, &end, 10);
            if (errno != 0 || *end != 0 || rows < 0 || rows > INT64_MAX) reply.status = DB_DRIVER;
            else db_write_i64(output, (int64_t)rows);
        } else {
            reply = pg_error(connection, result);
        }
        PQclear(result);
    }
    pg_free_parameters(&parameters);
    return reply;
}

static struct PgReply pg_next(struct PgSession *session, struct DbWriter *output)
{
    if (!session->cursor) return (struct PgReply){.status = DB_INVALID_STATE};
    if (session->drained) return (struct PgReply){.status = DB_SUCCESS};
    PGresult *result = PQgetResult(session->connection);
    if (result == NULL) {
        session->drained = true;
        return (struct PgReply){.status = PQstatus(session->connection) == CONNECTION_OK ? DB_DRIVER : DB_CONNECT};
    }
    struct PgReply reply = {.status = DB_SUCCESS};
    const ExecStatusType state = PQresultStatus(result);
    if (state == PGRES_SINGLE_TUPLE) reply.status = pg_write_row(result, output);
    else if (state != PGRES_TUPLES_OK) reply = pg_error(session->connection, result);
    PQclear(result);
    if (state != PGRES_SINGLE_TUPLE) {
        const struct PgReply drained = pg_drain(session);
        if (reply.status == DB_SUCCESS || drained.status == DB_CONNECT) return drained;
    }
    return reply;
}

static struct PgReply pg_dispatch(struct DbRequest *request, struct DbWriter *output)
{
    const int operation = request->operation;
    if (operation == DB_OPEN) return pg_open(request, output);
    if (operation != DB_PREPARE && operation != DB_EXECUTE && operation != DB_QUERY && request->payload.left != 0) {
        return (struct PgReply){.status = DB_BIND_OR_TYPE};
    }
    struct PgSession **link = &sessions;
    while (*link != NULL && (*link)->id != request->session) link = &(*link)->next;
    struct PgSession *session = *link;
    if (session == NULL) return (struct PgReply){.status = DB_CLOSED};
    if (operation >= DB_RELEASE) {
        if (session->metadata == NULL || request->statement != session->statement) return (struct PgReply){.status = DB_CLOSED};
    } else if (request->statement != 0) {
        return (struct PgReply){.status = DB_BIND_OR_TYPE};
    }
    if (operation == DB_CLOSE) return pg_close(link);
    if (session->cursor && operation != DB_NEXT && operation != DB_FINISH) return (struct PgReply){.status = DB_INVALID_STATE};
    if (session->metadata != NULL && operation >= DB_BEGIN && operation <= DB_ROLLBACK) {
        return (struct PgReply){.status = DB_INVALID_STATE};
    }
    if (operation == DB_PREPARE || operation == DB_EXECUTE || operation == DB_QUERY) {
        const PGTransactionStatusType state = PQtransactionStatus(session->connection);
        if (state == PQTRANS_UNKNOWN) return (struct PgReply){.status = DB_CONNECT};
        if (state == PQTRANS_INERROR) return (struct PgReply){.status = DB_INVALID_STATE};
    }
    switch (operation) {
    case DB_BEGIN: case DB_COMMIT: case DB_ROLLBACK: return pg_transaction(session, operation);
    case DB_PREPARE: return pg_prepare(session, &request->payload, output);
    case DB_RELEASE: return pg_release(session);
    case DB_EXECUTE: case DB_QUERY: return pg_execute(session, &request->payload, output, operation == DB_QUERY);
    case DB_NEXT: return pg_next(session, output);
    case DB_FINISH:
        if (!session->cursor) return (struct PgReply){.status = DB_SUCCESS};
        session->cursor = false;
        if (session->drained) return (struct PgReply){.status = DB_SUCCESS};
        return pg_drain(session);
    default: return (struct PgReply){.status = DB_BIND_OR_TYPE};
    }
}

int64_t aila_bytes_v1(const uint8_t *input, size_t size, uint8_t *target, size_t capacity)
{
    struct DbWriter output = {target, capacity};
    if (!db_write_byte(&output, DB_SUCCESS)) return -ENOSPC;
    struct DbRequest request;
    struct PgReply reply = {.status = DB_BIND_OR_TYPE};
    if (db_read_request(input, size, &request)) reply = pg_dispatch(&request, &output);
    if (reply.status != DB_SUCCESS) {
        output = (struct DbWriter){target, capacity};
        const char *state = reply.sql_state[0] == 0 ? NULL : reply.sql_state;
        if (!db_write_error(&output, reply.status, false, 0, state)) return -ENOSPC;
    }
    return (int64_t)(capacity - output.left);
}
