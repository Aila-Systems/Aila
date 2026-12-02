#if defined(__APPLE__)
#define _DARWIN_C_SOURCE
#else
#define _GNU_SOURCE
#endif

#include "darwin-runtime.h"

#include <limits.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdlib.h>
#include <time.h>

typedef void (*worker_entry)(void *context, void *core_stack);

struct worker_launch {
    worker_entry entry;
    void *context;
    void *core_stack;
    pthread_t thread;
    _Atomic uint32_t completed;
};

struct word_waiter {
    struct word_waiter *next;
    const _Atomic uint32_t *address;
    pthread_cond_t ready;
    bool notified;
};

static pthread_mutex_t waiting_words = PTHREAD_MUTEX_INITIALIZER;
static struct word_waiter *waiters;

static int init_condition(pthread_cond_t *condition)
{
#if defined(__APPLE__)
    return pthread_cond_init(condition, NULL);
#else
    // The Linux fixture uses the same elapsed-time semantics as Darwin.
    pthread_condattr_t attributes;
    const int initialized = pthread_condattr_init(&attributes);
    if (initialized != 0)
        return initialized;
    int error = pthread_condattr_setclock(&attributes, CLOCK_MONOTONIC);
    if (error == 0)
        error = pthread_cond_init(condition, &attributes);
    pthread_condattr_destroy(&attributes);
    return error;
#endif
}

static int wait_for_condition(pthread_cond_t *condition, const struct timespec *interval)
{
    if (interval == NULL)
        return pthread_cond_wait(condition, &waiting_words);
#if defined(__APPLE__)
    return pthread_cond_timedwait_relative_np(condition, &waiting_words, interval);
#else
    struct timespec deadline;
    if (clock_gettime(CLOCK_MONOTONIC, &deadline) < 0)
        return errno;
    deadline.tv_sec += interval->tv_sec;
    deadline.tv_nsec += interval->tv_nsec;
    if (deadline.tv_nsec >= 1000000000) {
        ++deadline.tv_sec;
        deadline.tv_nsec -= 1000000000;
    }
    return pthread_cond_timedwait(condition, &waiting_words, &deadline);
#endif
}

static int64_t wait_for_word(const _Atomic uint32_t *address, uint32_t expected,
                             const struct timespec *interval)
{
    if (interval != NULL && (interval->tv_sec < 0 || interval->tv_nsec < 0 || interval->tv_nsec >= 1000000000))
        return -22;
    struct word_waiter waiter = { .address = address };
    int error = init_condition(&waiter.ready);
    if (error != 0)
        return -aila_linux_errno(error);
    error = pthread_mutex_lock(&waiting_words);
    if (error == 0) {
        // The notifier takes this same lock after updating the word.
        // It cannot miss a waiter between the comparison and registration.
        if (atomic_load_explicit(address, memory_order_acquire) != expected) {
            error = EAGAIN;
        } else {
            waiter.next = waiters;
            waiters = &waiter;
            error = wait_for_condition(&waiter.ready, interval);
            struct word_waiter **link = &waiters;
            while (*link != &waiter)
                link = &(*link)->next;
            *link = waiter.next;
        }
        pthread_mutex_unlock(&waiting_words);
    }
    pthread_cond_destroy(&waiter.ready);
    return -aila_linux_errno(error);
}

static int64_t wake_word(const _Atomic uint32_t *address, int64_t limit)
{
    if (limit < 0 || limit > INT_MAX)
        return -22;
    const int locked = pthread_mutex_lock(&waiting_words);
    if (locked != 0)
        return -aila_linux_errno(locked);
    int64_t notified = 0;
    for (struct word_waiter *waiter = waiters; waiter != NULL && notified < limit; waiter = waiter->next) {
        if (waiter->address == address && !waiter->notified) {
            const int error = pthread_cond_signal(&waiter->ready);
            if (error != 0) {
                pthread_mutex_unlock(&waiting_words);
                return -aila_linux_errno(error);
            }
            waiter->notified = true;
            ++notified;
        }
    }
    pthread_mutex_unlock(&waiting_words);
    return notified;
}

int64_t aila_darwin_wait_word(const void *address, int64_t operation, int64_t value,
                              const struct timespec *interval)
{
    enum { linux_wait_private = 128, linux_wake_private = 129 };
    if ((uintptr_t)address % _Alignof(_Atomic uint32_t) != 0)
        return -22;
    if (operation == linux_wait_private)
        return wait_for_word(address, (uint32_t)value, interval);
    if (operation == linux_wake_private)
        return wake_word(address, value);
    return -38;
}

static void *run_worker(void *launch)
{
    struct worker_launch *worker = launch;
    worker->entry(worker->context, worker->core_stack);
    atomic_store_explicit(&worker->completed, 1, memory_order_release);
    wake_word(&worker->completed, 1);
    return NULL;
}

int64_t aila_darwin_start_worker(uintptr_t entry, void *context, void *core_stack, uintptr_t *handle)
{
    struct worker_launch *worker = malloc(sizeof(*worker));
    if (worker == NULL)
        return -12;
    worker->entry = (worker_entry)entry;
    worker->context = context;
    worker->core_stack = core_stack;
    atomic_init(&worker->completed, 0);
    const int error = pthread_create(&worker->thread, NULL, run_worker, worker);
    if (error != 0) {
        free(worker);
        return -aila_linux_errno(error);
    }
    *handle = (uintptr_t)worker;
    return 0;
}

int64_t aila_darwin_wait_worker(uintptr_t handle)
{
    const struct worker_launch *worker = (const struct worker_launch *)handle;
    while (atomic_load_explicit(&worker->completed, memory_order_acquire) == 0) {
        const int64_t result = wait_for_word(&worker->completed, 0, NULL);
        if (result < 0 && result != -11 && result != -4)
            return result;
    }
    return 0;
}

int64_t aila_darwin_retire_worker(uintptr_t handle)
{
    struct worker_launch *worker = (struct worker_launch *)handle;
    const int error = pthread_join(worker->thread, NULL);
    if (error == 0)
        free(worker);
    return -aila_linux_errno(error);
}
