#include <errno.h>
#include <time.h>

static int64_t my_clock_ms(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) return -1;
    return (int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

static struct MyReply my_open_connection(const struct DbOpenConfig *config, MYSQL **result)
{
    const bool verified = config->transport == DB_VERIFIED_TCP;
    const bool socket_path = config->host.length != 0 && config->host.data[0] == '/';
    if (config->database.length == 0 || config->host.length == 0 || config->user.length == 0 ||
        (verified && (socket_path || config->root_certificate.length == 0 || config->port == 0)) ||
        (!verified && (!socket_path || config->root_certificate.length != 0))) {
        return (struct MyReply){.status = DB_BIND_OR_TYPE};
    }
    if (config->query_timeout_ms != 0) return (struct MyReply){.status = DB_UNSUPPORTED};
    const int64_t timeout_seconds = config->connect_timeout_ms / 1000 + (config->connect_timeout_ms % 1000 != 0);
    if (timeout_seconds > UINT_MAX) return (struct MyReply){.status = DB_BIND_OR_TYPE};

    char *database = db_copy_c_string(config->database);
    char *host = db_copy_c_string(config->host);
    char *user = db_copy_c_string(config->user);
    char *password = db_copy_c_string(config->password);
    char *certificate = db_copy_c_string(config->root_certificate);
    struct MyReply reply = {.status = DB_BIND_OR_TYPE};
    MYSQL *connection = NULL;
    if (database != NULL && host != NULL && user != NULL && password != NULL && certificate != NULL) {
        connection = mysql_init(NULL);
        reply.status = DB_CAPACITY;
    }
    if (connection != NULL) {
        const enum mysql_ssl_mode mode = verified ? SSL_MODE_VERIFY_IDENTITY : SSL_MODE_DISABLED;
        const unsigned int protocol = verified ? MYSQL_PROTOCOL_TCP : MYSQL_PROTOCOL_SOCKET;
        const unsigned int timeout = (unsigned int)timeout_seconds;
        const unsigned int local_infile = 0;
        if (mysql_options(connection, MYSQL_OPT_PROTOCOL, &protocol) != 0 ||
            mysql_options(connection, MYSQL_OPT_SSL_MODE, &mode) != 0 ||
            (verified && mysql_options(connection, MYSQL_OPT_SSL_CA, certificate) != 0) ||
            (timeout != 0 && mysql_options(connection, MYSQL_OPT_CONNECT_TIMEOUT, &timeout) != 0) ||
            mysql_options(connection, MYSQL_SET_CHARSET_NAME, "utf8mb4") != 0 ||
            mysql_options(connection, MYSQL_OPT_LOCAL_INFILE, &local_infile) != 0) {
            reply = my_connection_error(connection, DB_CONNECT);
        } else {
            const int64_t start = my_clock_ms();
            if (mysql_real_connect(connection, verified ? host : "localhost", user, password, database,
                                   (unsigned int)config->port, verified ? NULL : host, 0) == NULL) {
                const int saved_errno = errno;
                reply = my_connection_error(connection, DB_CONNECT);
                const int64_t elapsed = my_clock_ms() - start;
                if (reply.status == DB_CONNECT && (saved_errno == ETIMEDOUT ||
                    (timeout > 0 && start >= 0 && elapsed >= timeout_seconds * 1000))) reply.status = DB_TIMEOUT;
            } else if ((mysql_get_ssl_cipher(connection) != NULL) != verified) {
                reply.status = DB_CONNECT;
            } else {
                reply.status = DB_SUCCESS;
            }
        }
    }
    free(database);
    free(host);
    free(user);
    free(password);
    free(certificate);
    if (reply.status == DB_SUCCESS) *result = connection;
    else if (connection != NULL) mysql_close(connection);
    return reply;
}
