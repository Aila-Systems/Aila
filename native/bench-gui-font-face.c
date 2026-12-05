#define _POSIX_C_SOURCE 200809L
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <pthread.h>

typedef int64_t (*adapter_fn)(const uint8_t *, size_t, uint8_t *, size_t);
enum { GLYPH_COUNT = 8, RESPONSE_CAPACITY = 4 + GLYPH_COUNT * (4 + 8192 * 25) };
typedef struct {
    adapter_fn call;
    const uint8_t *request;
    size_t request_len;
    unsigned loops;
    int64_t expected_size;
    uint64_t expected_hash;
    int failed;
} Worker;

static void *run_worker(void *arg) {
    Worker *worker = arg;
    uint8_t *response = calloc(RESPONSE_CAPACITY, 1);
    if (!response) { worker->failed = 1; return NULL; }
    for (unsigned iteration = 0; iteration < worker->loops; ++iteration) {
        int64_t size = worker->call(worker->request, worker->request_len,
            response, RESPONSE_CAPACITY);
        uint64_t check = 1469598103934665603u;
        for (int64_t index = 0; index < size; ++index)
            check = (check ^ response[index]) * 1099511628211u;
        if (size != worker->expected_size || check != worker->expected_hash) {
            worker->failed = 1;
            break;
        }
    }
    free(response);
    return NULL;
}

static uint64_t nanos(void) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000000000u + (uint64_t)now.tv_nsec;
}

int main(int argc, char **argv) {
    if (argc != 4 && argc != 5) return 2;
    void *lib = dlopen(argv[1], RTLD_NOW);
    if (!lib) { fprintf(stderr, "%s\n", dlerror()); return 2; }
    adapter_fn call = (adapter_fn)dlsym(lib, "aila_bytes_v1");
    if (!call) return 2;
    const size_t path_len = strlen(argv[2]);
    if (path_len < 1 || path_len > 4095) return 2;
    const unsigned loops = (unsigned)strtoul(argv[3], NULL, 10);
    if (loops < 1 || loops > 1000000) return 2;
    const size_t request_len = 14 + path_len + GLYPH_COUNT * 4;
    uint8_t *request = calloc(request_len, 1);
    uint8_t *response = calloc(RESPONSE_CAPACITY, 1);
    if (!request || !response) return 2;
    request[0] = 4;
    request[1] = (uint8_t)path_len;
    request[2] = (uint8_t)(path_len >> 8);
    request[7] = 0;
    request[8] = 0;
    request[9] = 12;
    request[10] = 0;
    request[11] = GLYPH_COUNT;
    memcpy(request + 14, argv[2], path_len);
    for (unsigned index = 0; index < GLYPH_COUNT; ++index)
        request[14 + path_len + index * 4] = 36 + index;
    int64_t result = call(request, request_len, response, RESPONSE_CAPACITY);
    if (result < 0) { fprintf(stderr, "font call failed: %lld\n", (long long)result); return 2; }
    uint64_t expected = 1469598103934665603u;
    for (int64_t index = 0; index < result; ++index)
        expected = (expected ^ response[index]) * 1099511628211u;
    if (argc == 5) {
        const unsigned count = (unsigned)strtoul(argv[4], NULL, 10);
        if (count < 1 || count > 16) return 2;
        pthread_t threads[16];
        Worker workers[16];
        for (unsigned index = 0; index < count; ++index) {
            workers[index] = (Worker){call, request, request_len, loops, result, expected, 0};
            if (pthread_create(&threads[index], NULL, run_worker, &workers[index]) != 0) return 2;
        }
        for (unsigned index = 0; index < count; ++index) {
            pthread_join(threads[index], NULL);
            if (workers[index].failed) return 2;
        }
        puts("concurrent outlines pass");
        return 0;
    }
    const uint64_t start = nanos();
    for (unsigned iteration = 0; iteration < loops; ++iteration) {
        result = call(request, request_len, response, RESPONSE_CAPACITY);
        if (result < 0) return 2;
    }
    const uint64_t elapsed = nanos() - start;
    uint64_t check = 1469598103934665603u;
    for (int64_t index = 0; index < result; ++index) check = (check ^ response[index]) * 1099511628211u;
    printf("%.3f us/call bytes=%lld hash=%llu\n", (double)elapsed / loops / 1000.0,
        (long long)result, (unsigned long long)check);
    free(response);
    free(request);
    dlclose(lib);
    return 0;
}
