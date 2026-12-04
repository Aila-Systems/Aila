#include <errno.h>
#include <inttypes.h>
#include <poll.h>
#include <stdio.h>
#include <time.h>

static char *pg_copy_span(struct DbSpan value)
{
    if (memchr(value.data, 0, value.length) != NULL) return NULL;
    char *text = malloc((size_t)value.length + 1);
    if (text == NULL) return NULL;
    memcpy(text, value.data, value.length);
    text[value.length] = 0;
    return text;
}

static int64_t pg_clock_ms(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) return -1;
    return (int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

static bool pg_env_is_set(const char *variable)
{
    const char *value = getenv(variable);
    return value != NULL && value[0] != 0;
}

static enum DbStatus pg_wait_connection(PGconn *connection, int64_t timeout_ms)
{
    const int64_t start = pg_clock_ms();
    if (start < 0) return DB_DRIVER;
    PostgresPollingStatusType phase = PGRES_POLLING_WRITING;
    for (;;) {
        if (phase == PGRES_POLLING_OK) return DB_SUCCESS;
        if (phase == PGRES_POLLING_FAILED) {
            return PQconnectionNeedsPassword(connection) || PQconnectionUsedPassword(connection) ? DB_AUTHENTICATION : DB_CONNECT;
        }
        int timeout = -1;
        if (timeout_ms > 0) {
            const int64_t since = pg_clock_ms() - start;
            if (since < 0) return DB_DRIVER;
            if (since >= timeout_ms) return DB_TIMEOUT;
            const int64_t left = timeout_ms - since;
            timeout = left > INT_MAX ? INT_MAX : (int)left;
        }
        if (phase != PGRES_POLLING_ACTIVE) {
            struct pollfd socket = {
                .fd = PQsocket(connection),
                .events = phase == PGRES_POLLING_READING ? POLLIN : POLLOUT,
            };
            if (socket.fd < 0) return DB_CONNECT;
            const int ready = poll(&socket, 1, timeout);
            if (ready == 0) continue;
            if (ready < 0 && errno == EINTR) continue;
            if (ready < 0) return DB_CONNECT;
        }
        phase = PQconnectPoll(connection);
    }
}

static enum DbStatus pg_open_connection(const struct DbOpenConfig *config, PGconn **result)
{
    const bool verified = config->transport == DB_VERIFIED_TCP;
    const bool local_host = config->host.length != 0 && config->host.data[0] == '/';
    if (config->database.length == 0 || config->host.length == 0 || config->user.length == 0 || config->port == 0 ||
        memchr(config->host.data, ',', config->host.length) != NULL ||
        (verified && (local_host || config->host.data[0] == '@' || config->root_certificate.length == 0)) ||
        (!verified && (!local_host || config->root_certificate.length != 0))) {
        return DB_BIND_OR_TYPE;
    }
    /* Prevent ambient connection parameters from changing the selected endpoint or credentials. */
    if (pg_env_is_set("PGHOSTADDR") || pg_env_is_set("PGSERVICE") ||
        (config->password.length == 0 && pg_env_is_set("PGPASSWORD"))) return DB_BIND_OR_TYPE;
    if (config->query_timeout_ms > INT_MAX) return DB_BIND_OR_TYPE;

    char *database = pg_copy_span(config->database);
    char *host = pg_copy_span(config->host);
    char *user = pg_copy_span(config->user);
    char *password = pg_copy_span(config->password);
    char *certificate = pg_copy_span(config->root_certificate);
    PGconn *connection = NULL;
    if (database != NULL && host != NULL && user != NULL && password != NULL && certificate != NULL) {
        char port[sizeof("65535")];
        char options[64];
        snprintf(port, sizeof(port), "%u", (unsigned)(uint16_t)config->port);
        snprintf(options, sizeof(options), "-c statement_timeout=%" PRId64, config->query_timeout_ms);
        const char *keys[] = {
            "dbname", "host", "port", "user", "password", "passfile", "sslmode", "sslrootcert",
            "gssencmode", "client_encoding", "options", NULL,
        };
        const char *values[] = {
            database, host, port, user, password, "/dev/null/aila-pgpass", verified ? "verify-full" : "disable",
            certificate, "disable", "UTF8", options, NULL,
        };
        connection = PQconnectStartParams(keys, values, 0);
    }
    free(database);
    free(host);
    free(user);
    free(password);
    free(certificate);
    if (connection == NULL) return DB_BIND_OR_TYPE;
    enum DbStatus status = PQstatus(connection) == CONNECTION_BAD ? DB_CONNECT : pg_wait_connection(connection, config->connect_timeout_ms);
    if (status == DB_SUCCESS && (PQsslInUse(connection) != 0) != verified) status = DB_CONNECT;
    if (status == DB_SUCCESS && PQsetnonblocking(connection, 0) != 0) status = DB_DRIVER;
    if (status == DB_SUCCESS) *result = connection;
    else PQfinish(connection);
    return status;
}
