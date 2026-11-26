#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <limits.h>
#include <openssl/pem.h>
#include <openssl/ssl.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>
#include <time.h>

// libcurl.so.4 public ABI subset. These option numbers include their ABI type
// bands. The adapter is built with OpenSSL headers and loads libcurl at runtime.
// https://github.com/curl/curl/blob/curl-8_18_0/include/curl/curl.h
enum {
    WRITE_DATA = 10001, URL = 10002, PROXY = 10004, WRITE_FUNCTION = 20011,
    HEADER_DATA = 10029, SSL_VERSION = 32, FOLLOW_LOCATION = 52,
    VERIFY_PEER = 64, MAX_REDIRS = 68, HEADER_FUNCTION = 20079, VERIFY_HOST = 81,
    HTTP_VERSION = 84, NO_SIGNAL = 99, SSL_CTX_FUNCTION = 20108,
    SSL_CTX_DATA = 10109, TIMEOUT_MS = 155, CONTENT_DECODING = 158,
    RESOLVE = 10203, CA_INFO_BLOB = 40309, PROTOCOLS_STR = 10318, REDIR_PROTOCOLS_STR = 10319,
    RESPONSE_CODE = 0x200002
};

enum {
    CURL_OK = 0, CURL_PROTOCOL = 1, CURL_INIT = 2, CURL_URL = 3,
    CURL_DNS = 6, CURL_CONNECT = 7, CURL_HTTP = 8, CURL_PARTIAL = 18,
    CURL_WRITE = 23, CURL_OOM = 27, CURL_TIMEOUT = 28, CURL_TLS = 35, CURL_REDIRECTS = 47,
    CURL_TLS_VERIFY = 60, CURL_SIZE = 63, CURL_BAD_CA = 77
};

enum { HEADER_LIMIT = 16384, BODY_LIMIT = 1048576, HOST_LIMIT = 253, PATH_LIMIT = 4096 };
struct CurlList;
struct CurlBlob { void *data; size_t len; unsigned int flags; };
struct CurlVersion {
    int age;
    const char *version;
    unsigned int version_num;
    const char *host;
    int features;
    const char *ssl_version;
};
struct Api {
    int (*global_init)(long);
    void (*global_cleanup)(void);
    char *(*version)(void);
    const struct CurlVersion *(*version_info)(int);
    void *(*easy_init)(void);
    void (*easy_cleanup)(void *);
    int (*setopt)(void *, int, ...);
    int (*getinfo)(void *, int, ...);
    int (*perform)(void *);
    struct CurlList *(*slist_append)(struct CurlList *, const char *);
    void (*slist_free)(struct CurlList *);

    __typeof__(SSL_CTX_get0_param) *verify_parameters;
    __typeof__(SSL_CTX_set_cert_store) *set_trust_store;
    __typeof__(SSL_CTX_set_keylog_callback) *set_keylog_callback;
    __typeof__(X509_VERIFY_PARAM_set_time) *set_time;
    __typeof__(X509_STORE_new) *store_new;
    __typeof__(X509_STORE_free) *store_free;
    __typeof__(X509_STORE_add_cert) *store_add;
    __typeof__(BIO_new_mem_buf) *bio_new;
    __typeof__(BIO_read) *bio_read;
    __typeof__(BIO_free) *bio_free;
    __typeof__(PEM_read_bio_X509_AUX) *pem_read;
    __typeof__(X509_free) *cert_free;
};

static bool load_api(struct Api *api, void *curl, void *ssl, void *crypto)
{
#define LOAD(library, field, symbol) do { \
    api->field = dlsym(library, #symbol); \
    if (api->field == NULL) return false; \
} while (0)
    LOAD(curl, global_init, curl_global_init);
    LOAD(curl, global_cleanup, curl_global_cleanup);
    LOAD(curl, version, curl_version);
    LOAD(curl, version_info, curl_version_info);
    LOAD(curl, easy_init, curl_easy_init);
    LOAD(curl, easy_cleanup, curl_easy_cleanup);
    LOAD(curl, setopt, curl_easy_setopt);
    LOAD(curl, getinfo, curl_easy_getinfo);
    LOAD(curl, perform, curl_easy_perform);
    LOAD(curl, slist_append, curl_slist_append);
    LOAD(curl, slist_free, curl_slist_free_all);
    LOAD(ssl, verify_parameters, SSL_CTX_get0_param);
    LOAD(ssl, set_trust_store, SSL_CTX_set_cert_store);
    LOAD(ssl, set_keylog_callback, SSL_CTX_set_keylog_callback);
    LOAD(crypto, set_time, X509_VERIFY_PARAM_set_time);
    LOAD(crypto, store_new, X509_STORE_new);
    LOAD(crypto, store_free, X509_STORE_free);
    LOAD(crypto, store_add, X509_STORE_add_cert);
    LOAD(crypto, bio_new, BIO_new_mem_buf);
    LOAD(crypto, bio_read, BIO_read);
    LOAD(crypto, bio_free, BIO_free);
    LOAD(crypto, pem_read, PEM_read_bio_X509_AUX);
    LOAD(crypto, cert_free, X509_free);
#undef LOAD
    return true;
}

struct Span { const uint8_t *bytes; size_t size; };
struct Request {
    uint16_t port;
    uint8_t redirects;
    int64_t deadline;
    time_t verify_time;
    char host[HOST_LIMIT + 1];
    char address[INET6_ADDRSTRLEN];
    char path[PATH_LIMIT + 1];
    struct Span ca;
};

static bool sized_span(struct Span *packet, struct Span *value)
{
    if (packet->size < 2) return false;
    size_t size = packet->bytes[0] + 256u * packet->bytes[1];
    if (size > packet->size - 2) return false;
    *value = (struct Span){packet->bytes + 2, size};
    packet->bytes += 2 + size;
    packet->size -= 2 + size;
    return true;
}

static bool string_field(struct Span *packet, char *result, size_t capacity)
{
    struct Span field;
    if (!sized_span(packet, &field) || field.size >= capacity
        || memchr(field.bytes, 0, field.size) != NULL) return false;
    memcpy(result, field.bytes, field.size);
    result[field.size] = 0;
    return true;
}

static int64_t signed_i64(const uint8_t *bytes)
{
    uint64_t bits = 0;
    for (unsigned int i = 0; i < 8; i++) bits |= (uint64_t)bytes[i] << (8 * i);
    int64_t value;
    memcpy(&value, &bits, sizeof(value));
    return value;
}

static bool alphanumeric(unsigned char byte)
{
    return (byte >= 'a' && byte <= 'z') || (byte >= 'A' && byte <= 'Z') || (byte >= '0' && byte <= '9');
}

static bool valid_hostname(const char *host)
{
    size_t label_size = 0;
    for (size_t i = 0; ; i++) {
        const unsigned char byte = (unsigned char)host[i];
        if (byte == '.' || byte == 0) {
            if (label_size == 0 || host[i - 1] == '-') return false;
            if (byte == 0) return true;
            label_size = 0;
        } else {
            if (!(alphanumeric(byte) || (byte == '-' && label_size > 0)) || label_size == 63) return false;
            label_size++;
        }
    }
}

static bool valid_path(const char *path)
{
    if (path[0] != '/') return false;
    for (const unsigned char *byte = (const unsigned char *)path; *byte != 0; byte++)
        if (*byte <= ' ' || *byte > '~' || *byte == '#' || *byte == '\\') return false;
    return true;
}

static bool decode(struct Span packet, struct Request *request)
{
    _Static_assert(sizeof(time_t) == sizeof(int64_t), "requires 64-bit time_t");
    if (packet.size < 28 || packet.bytes[0] != 1) return false;
    request->redirects = packet.bytes[1];
    request->port = packet.bytes[2] + 256u * packet.bytes[3];
    request->deadline = signed_i64(packet.bytes + 4);
    request->verify_time = signed_i64(packet.bytes + 12);
    if (request->redirects > 8 || request->port == 0 || request->deadline < 0) return false;
    packet.bytes += 20;
    packet.size -= 20;
    return string_field(&packet, request->host, sizeof(request->host))
        && string_field(&packet, request->address, sizeof(request->address))
        && string_field(&packet, request->path, sizeof(request->path))
        && sized_span(&packet, &request->ca) && request->ca.size > 0 && packet.size == 0
        && valid_hostname(request->host) && valid_path(request->path);
}

struct Trust { const struct Api *api; const struct Request *request; };

static bool whitespace_only(const struct Api *api, BIO *input)
{
    char chunk[128];
    int size;
    while ((size = api->bio_read(input, chunk, sizeof(chunk))) > 0)
        for (int i = 0; i < size; i++)
            if (chunk[i] != ' ' && chunk[i] != '\n' && chunk[i] != '\r' && chunk[i] != '\t') return false;
    return true;
}

static int tls_parameters(void *handle, void *native, void *user)
{
    (void)handle;
    SSL_CTX *context = native;
    const struct Trust *trust = user;
    const struct Api *api = trust->api;
    const struct Request *request = trust->request;
    X509_VERIFY_PARAM *parameters = api->verify_parameters(context);
    if (parameters == NULL) return CURL_TLS_VERIFY;
    BIO *input = api->bio_new(request->ca.bytes, (int)request->ca.size);
    if (input == NULL) return CURL_OOM;
    X509 *root = api->pem_read(input, NULL, NULL, NULL);
    X509_STORE *store = NULL;
    int status = CURL_BAD_CA;
    if (root != NULL && whitespace_only(api, input)) {
        store = api->store_new();
        if (store == NULL) status = CURL_OOM;
        else if (api->store_add(store, root) == 1) {
            api->set_trust_store(context, store);
            store = NULL; // SSL_CTX now owns it.
            api->set_time(parameters, request->verify_time);
            api->set_keylog_callback(context, NULL);
            status = CURL_OK;
        }
    }
    api->store_free(store);
    api->cert_free(root);
    api->bio_free(input);
    return status;
}

struct Capture { uint8_t *bytes; size_t used; size_t limit; bool overflow; };
struct Response {
    struct Capture headers;
    struct Capture body;
    int status;
    bool location;
    bool follow;
};

static size_t collect(char *data, size_t size, size_t count, void *user)
{
    struct Capture *capture = user;
    if (size != 0 && count > (capture->limit - capture->used) / size) {
        capture->overflow = true;
        return 0;
    }
    const size_t length = size * count;
    if (length > 0) memcpy(capture->bytes + capture->used, data, length);
    capture->used += length;
    return length;
}

static size_t collect_headers(char *data, size_t size, size_t count, void *user)
{
    struct Response *response = user;
    if (size == 1 && count >= 5 && memcmp(data, "HTTP/", 5) == 0) {
        response->headers.used = 0;
        response->body.used = 0;
        response->status = 0;
        response->location = false;
        const char *space = memchr(data, ' ', count);
        if (space != NULL && data + count - space > 3
            && space[1] >= '0' && space[1] <= '9'
            && space[2] >= '0' && space[2] <= '9'
            && space[3] >= '0' && space[3] <= '9')
            response->status = (space[1] - '0') * 100 + (space[2] - '0') * 10 + space[3] - '0';
    } else if (size == 1 && count >= 9 && strncasecmp(data, "Location:", 9) == 0) {
        response->location = true;
    }
    return collect(data, size, count, &response->headers);
}

static size_t collect_body(char *data, size_t size, size_t count, void *user)
{
    struct Response *response = user;
    const int status = response->status;
    if (response->follow && response->location && (status == 301 || status == 302 || status == 303
        || status == 307 || status == 308)) {
        if (size > 0 && count > SIZE_MAX / size) return 0;
        return size * count;
    }
    return collect(data, size, count, &response->body);
}

static int curl_error(int status, const struct Capture *header, const struct Capture *body)
{
    switch (status) {
    case CURL_OK: return 0;
    case CURL_PROTOCOL: return -EPROTONOSUPPORT;
    case CURL_INIT: return -ENOSYS;
    case CURL_URL: return -EINVAL;
    case CURL_DNS: return -EHOSTUNREACH;
    case CURL_CONNECT: return -ECONNREFUSED;
    case CURL_HTTP:
    case CURL_PARTIAL: return -EBADMSG;
    case CURL_WRITE: return header->overflow || body->overflow ? -E2BIG : -EIO;
    case CURL_OOM: return -ENOMEM;
    case CURL_TIMEOUT: return -ETIMEDOUT;
    case CURL_REDIRECTS: return -ELOOP;
    case CURL_TLS: return -EPROTO;
    case CURL_TLS_VERIFY:
    case CURL_BAD_CA: return -EACCES;
    case CURL_SIZE: return -E2BIG;
    default: return -EIO;
    }
}

static long remaining_millis(int64_t deadline)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) return -errno;
    const int64_t elapsed = (int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
    if (deadline <= elapsed) return -ETIMEDOUT;
    const int64_t budget = deadline - elapsed;
    return budget > LONG_MAX ? LONG_MAX : (long)budget;
}

static int64_t transfer(const struct Api *api, const struct Request *request, uint8_t *output, size_t capacity)
{
    char url[HOST_LIMIT + PATH_LIMIT + 22];
    snprintf(url, sizeof(url), "https://%s:%u%s", request->host, (unsigned int)request->port, request->path);
    if (request->address[0] == 0 || request->redirects > 0) {
        const struct CurlVersion *version = api->version_info(0);
        if (version == NULL || (version->features & (1 << 7)) == 0) return -ENOSYS; // CURL_VERSION_ASYNCHDNS
    }
    struct CurlList *resolved = NULL;
    if (request->address[0] != 0) {
        uint8_t address[16];
        const bool ipv6 = inet_pton(AF_INET6, request->address, address) == 1;
        if (!ipv6 && inet_pton(AF_INET, request->address, address) != 1) return -EINVAL;
        char entry[HOST_LIMIT + INET6_ADDRSTRLEN + 12];
        snprintf(entry, sizeof(entry), "%s:%u:%s%s%s", request->host, (unsigned int)request->port,
                 ipv6 ? "[" : "", request->address, ipv6 ? "]" : "");
        resolved = api->slist_append(NULL, entry);
        if (resolved == NULL) return -ENOMEM;
    }
    struct Response received = {
        .headers = {output + 4, 0, HEADER_LIMIT, false},
        .body = {output + 4 + HEADER_LIMIT, 0, capacity - 4 - HEADER_LIMIT, false},
        .follow = request->redirects > 0,
    };
    struct Trust trust = {api, request};
    struct CurlBlob ca = {(void *)request->ca.bytes, request->ca.size, 0};
    void *handle = api->easy_init();
    int status = CURL_OOM;
    long budget = 0;
    if (handle != NULL) {
        status = CURL_OK;
#define SET(key, value) do { if (status == CURL_OK) status = api->setopt(handle, key, value); } while (0)
        SET(URL, url);
        SET(PROTOCOLS_STR, "https");
        SET(REDIR_PROTOCOLS_STR, "https");
        SET(PROXY, "");
        SET(RESOLVE, resolved);
        SET(FOLLOW_LOCATION, received.follow ? 1L : 0L);
        SET(MAX_REDIRS, (long)request->redirects);
        SET(NO_SIGNAL, 1L);
        SET(HTTP_VERSION, 2L); // HTTP/1.1
        SET(SSL_VERSION, 6L); // Require at least TLS 1.2.
        SET(VERIFY_PEER, 1L);
        SET(VERIFY_HOST, 2L);
        SET(CA_INFO_BLOB, &ca);
        SET(SSL_CTX_FUNCTION, tls_parameters);
        SET(SSL_CTX_DATA, &trust);
        SET(CONTENT_DECODING, 0L);
        SET(WRITE_FUNCTION, collect_body);
        SET(WRITE_DATA, &received);
        SET(HEADER_FUNCTION, collect_headers);
        SET(HEADER_DATA, &received);
        if (status == CURL_OK) {
            budget = remaining_millis(request->deadline);
            if (budget > 0) SET(TIMEOUT_MS, budget);
        }
#undef SET
        if (status == CURL_OK && budget > 0) status = api->perform(handle);
    }
    long response = 0;
    if (status == CURL_OK && budget > 0) status = api->getinfo(handle, RESPONSE_CODE, &response);
    if (handle != NULL) api->easy_cleanup(handle);
    api->slist_free(resolved);
    if (status != CURL_OK) return curl_error(status, &received.headers, &received.body);
    if (budget < 0) return budget;
    if (response < 100 || response > 599) return -EBADMSG;
    const size_t header_size = received.headers.used;
    const size_t body_size = received.body.used;
    memmove(output + 4 + header_size, received.body.bytes, body_size);
    output[0] = (uint8_t)(response % 256);
    output[1] = (uint8_t)(response / 256);
    output[2] = (uint8_t)(header_size % 256);
    output[3] = (uint8_t)(header_size / 256);
    return (int64_t)(4 + header_size + body_size);
}

static struct Api openssl_provider;
static pthread_once_t provider_once = PTHREAD_ONCE_INIT;
static const char *provider_version;

static void load_provider(void)
{
    void *curl = dlopen("libcurl.so.4", RTLD_NOW | RTLD_LOCAL);
    void *ssl = dlopen("libssl.so.3", RTLD_NOW | RTLD_LOCAL);
    void *crypto = dlopen("libcrypto.so.3", RTLD_NOW | RTLD_LOCAL);
    struct Api *api = &openssl_provider;
    if (curl != NULL && ssl != NULL && crypto != NULL && load_api(api, curl, ssl, crypto)
        && api->global_init(3L) == CURL_OK) {
        const struct CurlVersion *info = api->version_info(0);
        if (info != NULL && info->ssl_version != NULL && strncmp(info->ssl_version, "OpenSSL/3.", 10) == 0) {
            // A resolver thread can outlive a timed-out transfer. Keep the
            // approved provider loaded until process exit.
            provider_version = api->version();
            if (provider_version != NULL) return;
        }
        api->global_cleanup();
    }
    if (crypto != NULL) dlclose(crypto);
    if (ssl != NULL) dlclose(ssl);
    if (curl != NULL) dlclose(curl);
}

int64_t ailang_bytes_v1(const uint8_t *bytes, size_t length, uint8_t *output, size_t capacity)
{
    struct Request request;
    if (length > 0 && (capacity < 4 + HEADER_LIMIT || capacity > 4 + HEADER_LIMIT + BODY_LIMIT
        || !decode((struct Span){bytes, length}, &request))) return -EINVAL;
    if (pthread_once(&provider_once, load_provider) != 0 || provider_version == NULL) return -ENOSYS;
    if (length > 0) return transfer(&openssl_provider, &request, output, capacity);
    const size_t size = strlen(provider_version);
    if (size > capacity) return -ENOSPC;
    memcpy(output, provider_version, size);
    return (int64_t)size;
}
