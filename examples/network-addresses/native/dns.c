#define _DEFAULT_SOURCE
#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <errno.h>
#include <gnu/libc-version.h>
#include <netdb.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { HOST_LIMIT = 254, ADDRESS_BYTES = 17, MAX_RESULTS = 32, MAX_IN_FLIGHT = 8 };
static atomic_uint active_lookups;

struct Lookup {
    char hostname[HOST_LIMIT + 1];
    int family;
    size_t limit;
    size_t size;
    uint8_t addresses[ADDRESS_BYTES * MAX_RESULTS];
    int error;
    bool ready;
    pthread_mutex_t mutex;
    pthread_cond_t ready_signal;
    atomic_uint owners;
};

static bool valid_name(const uint8_t *hostname, size_t size)
{
    if (size < 1 || size > HOST_LIMIT) return false;
    if (hostname[size - 1] == '.') size--;
    if (size < 1 || size > 253) return false;
    size_t label = 0;
    bool symbolic = false;
    for (size_t i = 0; i < size; i++) {
        const uint8_t byte = hostname[i];
        const bool letter = (byte >= 'a' && byte <= 'z') || (byte >= 'A' && byte <= 'Z');
        const bool digit = byte >= '0' && byte <= '9';
        if (byte == '.') {
            if (label == 0 || hostname[i - 1] == '-') return false;
            label = 0;
        } else {
            if (label == 63 || !(letter || digit || (byte == '-' && label > 0))) return false;
            label++;
            symbolic |= !digit;
        }
    }
    if (!symbolic || label == 0 || hostname[size - 1] == '-') return false;
    char text[HOST_LIMIT + 1];
    memcpy(text, hostname, size);
    text[size] = 0;
    struct in_addr numeric;
    return inet_aton(text, &numeric) == 0;
}

static int resolver_error(int result)
{
    switch (result) {
    case 0: return 0;
    case EAI_NONAME: return -ENOENT;
    case EAI_AGAIN: return -EAGAIN;
    case EAI_MEMORY: return -ENOMEM;
    case EAI_FAMILY: return -EAFNOSUPPORT;
    case EAI_SYSTEM: return errno != 0 ? -errno : -EIO;
    default: return -EIO;
    }
}

static bool to_address(const struct addrinfo *info, uint8_t packed[ADDRESS_BYTES])
{
    if (info->ai_addr == NULL) return false;
    if (info->ai_family == AF_INET && info->ai_addrlen >= sizeof(struct sockaddr_in)) {
        const struct sockaddr_in *address = (const struct sockaddr_in *)info->ai_addr;
        packed[0] = 4;
        memcpy(packed + 1, &address->sin_addr, 4);
        return true;
    }
    if (info->ai_family == AF_INET6 && info->ai_addrlen >= sizeof(struct sockaddr_in6)) {
        const struct sockaddr_in6 *address = (const struct sockaddr_in6 *)info->ai_addr;
        if (address->sin6_scope_id != 0) return false;
        packed[0] = 6;
        memcpy(packed + 1, &address->sin6_addr, 16);
        return true;
    }
    return false;
}

static int capture(struct Lookup *lookup, const struct addrinfo *results)
{
    for (const struct addrinfo *entry = results; entry != NULL; entry = entry->ai_next) {
        uint8_t packed[ADDRESS_BYTES] = {0};
        if (!to_address(entry, packed)) continue;
        size_t offset = 0;
        while (offset < lookup->size && memcmp(lookup->addresses + offset, packed, ADDRESS_BYTES) != 0)
            offset += ADDRESS_BYTES;
        if (offset < lookup->size) continue;
        if (lookup->size == lookup->limit) return -E2BIG;
        memcpy(lookup->addresses + offset, packed, ADDRESS_BYTES);
        lookup->size += ADDRESS_BYTES;
    }
    return lookup->size > 0 ? 0 : -ENOENT;
}

static bool claim_slot(void)
{
    unsigned int active = atomic_load(&active_lookups);
    while (active < MAX_IN_FLIGHT) {
        if (atomic_compare_exchange_weak(&active_lookups, &active, active + 1)) return true;
    }
    return false;
}

static void release(struct Lookup *lookup)
{
    if (atomic_fetch_sub(&lookup->owners, 1) == 1) {
        pthread_cond_destroy(&lookup->ready_signal);
        pthread_mutex_destroy(&lookup->mutex);
        atomic_fetch_sub(&active_lookups, 1);
        free(lookup);
    }
}

static void *resolve_thread(void *argument)
{
    struct Lookup *lookup = argument;
    struct addrinfo hints = { .ai_family = lookup->family, .ai_socktype = SOCK_STREAM };
    struct addrinfo *results = NULL;
    int error = resolver_error(getaddrinfo(lookup->hostname, NULL, &hints, &results));
    if (error == 0) error = capture(lookup, results);
    if (results != NULL) freeaddrinfo(results);
    pthread_mutex_lock(&lookup->mutex);
    lookup->error = error;
    lookup->ready = true;
    pthread_cond_signal(&lookup->ready_signal);
    pthread_mutex_unlock(&lookup->mutex);
    release(lookup);
    return NULL;
}

static int initialize(struct Lookup *lookup)
{
    int status = pthread_mutex_init(&lookup->mutex, NULL);
    if (status != 0) return status;
    pthread_condattr_t attributes;
    status = pthread_condattr_init(&attributes);
    if (status == 0) {
        status = pthread_condattr_setclock(&attributes, CLOCK_MONOTONIC);
        if (status == 0) status = pthread_cond_init(&lookup->ready_signal, &attributes);
        pthread_condattr_destroy(&attributes);
    }
    if (status != 0) pthread_mutex_destroy(&lookup->mutex);
    return status;
}

static int start(struct Lookup *lookup)
{
    pthread_attr_t attributes;
    int status = pthread_attr_init(&attributes);
    if (status != 0) return status;
    status = pthread_attr_setdetachstate(&attributes, PTHREAD_CREATE_DETACHED);
    if (status == 0) {
        pthread_t thread;
        status = pthread_create(&thread, &attributes, resolve_thread, lookup);
    }
    pthread_attr_destroy(&attributes);
    return status;
}

static int64_t lookup_name(const uint8_t *host, size_t length, int family, struct timespec deadline,
                           uint8_t *output, size_t capacity)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) return -errno;
    if (now.tv_sec > deadline.tv_sec || (now.tv_sec == deadline.tv_sec && now.tv_nsec >= deadline.tv_nsec))
        return -ETIMEDOUT;
    if (!claim_slot()) return -EAGAIN;
    struct Lookup *lookup = calloc(1, sizeof(*lookup));
    if (lookup == NULL) {
        atomic_fetch_sub(&active_lookups, 1);
        return -ENOMEM;
    }
    int status = initialize(lookup);
    if (status != 0) {
        free(lookup);
        atomic_fetch_sub(&active_lookups, 1);
        return -status;
    }
    atomic_init(&lookup->owners, 2);
    memcpy(lookup->hostname, host, length);
    lookup->family = family;
    lookup->limit = capacity;
    status = start(lookup);
    if (status != 0) {
        release(lookup);
        release(lookup);
        return -status;
    }
    pthread_mutex_lock(&lookup->mutex);
    while (!lookup->ready && status == 0)
        status = pthread_cond_timedwait(&lookup->ready_signal, &lookup->mutex, &deadline);
    int64_t result = -status;
    if (status == 0) {
        result = lookup->error;
        if (result == 0) {
            memcpy(output, lookup->addresses, lookup->size);
            result = (int64_t)lookup->size;
        }
    }
    pthread_mutex_unlock(&lookup->mutex);
    release(lookup);
    return result;
}

int64_t ailang_bytes_v1(const uint8_t *input, size_t size, uint8_t *output, size_t capacity)
{
    if (size == 1 && input[0] == 0) {
        char report[64];
        const int length = snprintf(report, sizeof(report), "glibc NSS %s", gnu_get_libc_version());
        if (length < 0 || (size_t)length >= sizeof(report) || (size_t)length > capacity) return -ENOSPC;
        memcpy(output, report, (size_t)length);
        return length;
    }
    if (size < 11 || input[0] != 1 || capacity < ADDRESS_BYTES || capacity > ADDRESS_BYTES * MAX_RESULTS
        || capacity % ADDRESS_BYTES != 0 || !valid_name(input + 10, size - 10)) return -EINVAL;
    int family = AF_UNSPEC;
    if (input[1] == 4) family = AF_INET;
    else if (input[1] == 6) family = AF_INET6;
    else if (input[1] != 0) return -EINVAL;
    uint64_t millis = 0;
    for (unsigned int index = 0; index < 8; index++) millis |= (uint64_t)input[index + 2] << (index * 8);
    _Static_assert(sizeof(time_t) == sizeof(int64_t), "requires 64-bit time_t");
    if (millis > INT64_MAX) return -EINVAL;
    struct timespec deadline = { (time_t)(millis / 1000), (long)(millis % 1000) * 1000000 };
    return lookup_name(input + 10, size - 10, family, deadline, output, capacity);
}
