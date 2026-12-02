#if defined(__APPLE__)
#define _DARWIN_C_SOURCE
#else
#define _GNU_SOURCE
#endif

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <sched.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "darwin-path.h"
#include "darwin-runtime.h"
#if defined(AILA_DARWIN_FFI)
#include <dlfcn.h>
#include "ffi-abi.h"
#endif

// The entry installs its execution stack from a separate bootstrap stack so
// the first bridge call can use the original C stack. The entry never returns.
_Noreturn void aila_darwin_start(const uintptr_t *arguments, void *workspace,
                                void *bootstrap_stack);

int aila_linux_errno(int error)
{
    if (error == ENOTSUP || error == EOPNOTSUPP) return 95;
    switch (error) {
    case EAGAIN: return 11;
    case EDEADLK: return 35;
    case ENAMETOOLONG: return 36;
    case ENOSYS: return 38;
    case ENOTEMPTY: return 39;
    case ELOOP: return 40;
    case EPROTO: return 71;
    case EOVERFLOW: return 75;
    case ENOTSOCK: return 88;
    case EDESTADDRREQ: return 89;
    case EMSGSIZE: return 90;
    case EPROTOTYPE: return 91;
    case ENOPROTOOPT: return 92;
    case EPROTONOSUPPORT: return 93;
    case ESOCKTNOSUPPORT: return 94;
    case EPFNOSUPPORT: return 96;
    case EAFNOSUPPORT: return 97;
    case EADDRINUSE: return 98;
    case EADDRNOTAVAIL: return 99;
    case ENETDOWN: return 100;
    case ENETUNREACH: return 101;
    case ENETRESET: return 102;
    case ECONNABORTED: return 103;
    case ECONNRESET: return 104;
    case ENOBUFS: return 105;
    case EISCONN: return 106;
    case ENOTCONN: return 107;
    case ESHUTDOWN: return 108;
    case ETOOMANYREFS: return 109;
    case ETIMEDOUT: return 110;
    case ECONNREFUSED: return 111;
    case EHOSTDOWN: return 112;
    case EHOSTUNREACH: return 113;
    case EALREADY: return 114;
    case EINPROGRESS: return 115;
    default: return error >= 0 && error <= 34 ? error : 5;
    }
}

static int directory_fd(int64_t fd)
{
    return fd == -100 ? AT_FDCWD : (int)fd;
}

static int64_t open_path(int64_t fd, const char *path, int64_t flags, mode_t mode)
{
    // The shared emitter uses Linux AArch64 values for these options.
    if ((flags & ~0x8cec3) != 0 || (flags & 3) == 3)
        return -22;
    int options = O_RDONLY;
    if ((flags & 3) == 1) options = O_WRONLY;
    if ((flags & 3) == 2) options = O_RDWR;
    if (flags & 0x40) options |= O_CREAT;
    if (flags & 0x80) options |= O_EXCL;
    if (flags & 0x200) options |= O_TRUNC;
    if (flags & 0x400) options |= O_APPEND;
    if (flags & 0x800) options |= O_NONBLOCK;
    if (flags & 0x4000) options |= O_DIRECTORY;
    if (flags & 0x8000) options |= O_NOFOLLOW;
    if (flags & 0x80000) options |= O_CLOEXEC;
    return status(openat(directory_fd(fd), path, options, mode));
}

// Wire layout used by the shared AArch64 emitter for OpenAtScoped.
struct arm64_open_how {
    uint64_t flags;
    uint64_t mode;
    uint64_t resolve;
};

static int64_t open_scoped_directory(int fd, const char *name,
                                     const struct arm64_open_how *how, size_t size)
{
    const uint64_t directory_cloexec_nofollow = 0x8c000;
    const uint64_t beneath_no_links_no_mounts = 0x0d;
    if (size != sizeof(*how) || how->flags != directory_cloexec_nofollow ||
        how->mode != 0 || how->resolve != beneath_no_links_no_mounts)
        return -22;
    // The SDK passes a validated EntryName or "." relative to an open directory.
    if (name[0] == '/' || strcmp(name, "..") == 0)
        return -18;
    if (name[0] == '\0' || strchr(name, '/') != NULL)
        return -22;

    struct stat parent;
    if (fstat(fd, &parent) < 0)
        return linux_error();
    int options = O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW;
#if defined(__APPLE__)
    options |= O_NOFOLLOW_ANY;
#endif
    const int child = openat(fd, name, options);
    if (child < 0) {
        const int error = linux_error();
        // The scoped directory contract classifies a symlink as a non-directory.
        return error == -40 ? -20 : error;
    }

    struct stat opened;
    int error = 0;
    if (fstat(child, &opened) < 0)
        error = linux_error();
    else if (parent.st_dev != opened.st_dev)
        error = -18;
    if (error != 0) {
        close(child);
        return error;
    }
    return child;
}

static int64_t unlink_path(int fd, const char *path, int64_t flags)
{
    const int linux_remove_directory = 0x200;
    if (flags != 0 && flags != linux_remove_directory)
        return -22;
    const int selected = flags == linux_remove_directory ? AT_REMOVEDIR : 0;
    if (unlinkat(fd, path, selected) == 0)
        return 0;
    const int error = linux_error();
    // Darwin can report EPERM for unlinking a directory. Preserve EPERM for
    // files and links, and use the runtime's EISDIR for an actual directory.
    struct stat entry;
    if (error == -1 && selected == 0 &&
        fstatat(fd, path, &entry, AT_SYMLINK_NOFOLLOW) == 0 && S_ISDIR(entry.st_mode))
        return -21;
    return error;
}

static int64_t map_buffer(size_t length)
{
    void *buffer = mmap(NULL, length, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    return buffer == MAP_FAILED ? linux_error() : (intptr_t)buffer;
}

static int64_t grow_buffer(void *previous, size_t old_size, size_t new_size)
{
    const int64_t mapped = map_buffer(new_size);
    if (mapped < 0)
        return mapped;
    void *buffer = (void *)(intptr_t)mapped;
    memcpy(buffer, previous, old_size < new_size ? old_size : new_size);
    if (munmap(previous, old_size) == 0)
        return mapped;
    const int error = linux_error();
    munmap(buffer, new_size);
    return error;
}

static void copy_stat(const struct stat *source, unsigned char *destination)
{
    enum {
        stat_wire_size = 128,
        device_offset = 0,
        inode_offset = 8,
        mode_offset = 16,
        size_offset = 48,
        modified_seconds_offset = 88,
        modified_nanos_offset = 96
    };
    const uint64_t device = source->st_dev;
    const uint64_t inode = source->st_ino;
    const uint32_t mode = source->st_mode;
    const int64_t size = source->st_size;
#if defined(__APPLE__)
    const struct timespec modified = source->st_mtimespec;
#else
    const struct timespec modified = source->st_mtim;
#endif
    const int64_t seconds = modified.tv_sec;
    const int64_t nanos = modified.tv_nsec;
    memset(destination, 0, stat_wire_size);
    memcpy(destination + device_offset, &device, sizeof(device));
    memcpy(destination + inode_offset, &inode, sizeof(inode));
    memcpy(destination + mode_offset, &mode, sizeof(mode));
    memcpy(destination + size_offset, &size, sizeof(size));
    memcpy(destination + modified_seconds_offset, &seconds, sizeof(seconds));
    memcpy(destination + modified_nanos_offset, &nanos, sizeof(nanos));
}

struct directory_reader {
    int fd;
    DIR *stream;
    uint64_t position;
    const struct dirent *pending;
    struct directory_reader *next;
};

static struct directory_reader *directories;
static atomic_flag directory_lock = ATOMIC_FLAG_INIT;
static atomic_flag descriptor_lock = ATOMIC_FLAG_INIT;

static void lock_flag(atomic_flag *lock)
{
    while (atomic_flag_test_and_set_explicit(lock, memory_order_acquire))
        sched_yield();
}

void aila_lock_descriptors(void) { lock_flag(&descriptor_lock); }
void aila_unlock_descriptors(void) { atomic_flag_clear_explicit(&descriptor_lock, memory_order_release); }

static struct directory_reader *directory_reader(int fd)
{
    for (struct directory_reader *reader = directories; reader != NULL; reader = reader->next) {
        if (reader->fd == fd)
            return reader;
    }
    struct directory_reader *reader = calloc(1, sizeof(*reader));
    if (reader == NULL)
        return NULL;
    const int duplicate = fcntl(fd, F_DUPFD_CLOEXEC, 0);
    if (duplicate >= 0) {
        reader->stream = fdopendir(duplicate);
        if (reader->stream == NULL) {
            const int error = errno;
            close(duplicate);
            errno = error;
        }
    }
    if (reader->stream == NULL) {
        const int error = errno;
        free(reader);
        errno = error;
        return NULL;
    }
    reader->fd = fd;
    reader->next = directories;
    directories = reader;
    return reader;
}

static void close_directory(int fd)
{
    for (struct directory_reader **link = &directories; *link != NULL; link = &(*link)->next) {
        struct directory_reader *reader = *link;
        if (reader->fd != fd)
            continue;
        *link = reader->next;
        closedir(reader->stream);
        free(reader);
        return;
    }
}

static int64_t read_directory(int fd, unsigned char *output, size_t capacity)
{
    struct directory_reader *reader = directory_reader(fd);
    if (reader == NULL)
        return linux_error();
    size_t used = 0;
    while (true) {
        if (reader->pending == NULL) {
            errno = 0;
            reader->pending = readdir(reader->stream);
            if (reader->pending == NULL)
                return errno != 0 && used == 0 ? linux_error() : (int64_t)used;
        }
        const struct dirent *entry = reader->pending;
        const size_t name_size = strlen(entry->d_name) + 1;
        const size_t size = (19 + name_size + 7) & ~(size_t)7;
        if (size > capacity - used)
            return used == 0 ? -22 : (int64_t)used;
        unsigned char *record = output + used;
        const uint64_t inode = entry->d_ino;
        const uint64_t position = ++reader->position;
        const uint16_t count = (uint16_t)size;
        memset(record, 0, size);
        memcpy(record, &inode, sizeof(inode));
        memcpy(record + 8, &position, sizeof(position));
        memcpy(record + 16, &count, sizeof(count));
        record[18] = entry->d_type;
        memcpy(record + 19, entry->d_name, name_size);
        used += size;
        reader->pending = NULL;
    }
}

static int64_t open_pipe_locked(int *ends, int64_t flags)
{
    if (flags != 0x80000)
        return -22;
    if (pipe(ends) < 0)
        return linux_error();
    if (fcntl(ends[0], F_SETFD, FD_CLOEXEC) == 0 && fcntl(ends[1], F_SETFD, FD_CLOEXEC) == 0)
        return 0;
    const int error = linux_error();
    close(ends[0]);
    close(ends[1]);
    return error;
}

static int64_t open_pipe(int *ends, int64_t flags)
{
    aila_lock_descriptors();
    const int64_t result = open_pipe_locked(ends, flags);
    aila_unlock_descriptors();
    return result;
}

static int64_t fork_command(void)
{
    // The child can only inherit descriptors whose close-on-exec setup
    // already completed. Both flags are held by the thread calling fork.
    aila_lock_descriptors();
    lock_flag(&directory_lock);
    const int64_t result = status(fork());
    atomic_flag_clear_explicit(&directory_lock, memory_order_release);
    aila_unlock_descriptors();
    return result;
}

static int64_t descriptor_control(int fd, int64_t operation, int64_t value)
{
    enum {
        linux_set_descriptor_flags = 2,
        linux_set_status_flags = 4,
        linux_duplicate_cloexec = 1030,
        linux_nonblocking = 0x800
    };
    switch (operation) {
    case linux_set_descriptor_flags:
        if (value == 0) return status(fcntl(fd, F_SETFD, 0));
        break;
    case linux_set_status_flags:
        if (value == linux_nonblocking) return status(fcntl(fd, F_SETFL, O_NONBLOCK));
        break;
    case linux_duplicate_cloexec:
        if (value >= 0 && value <= INT_MAX)
            return status(fcntl(fd, F_DUPFD_CLOEXEC, (int)value));
        break;
    }
    return -22;
}

static int64_t wait_for_descriptors(struct pollfd *descriptors, int64_t count,
                                    const struct timespec *interval)
{
    _Static_assert(sizeof(struct pollfd) == 8 && offsetof(struct pollfd, fd) == 0 &&
                   offsetof(struct pollfd, events) == 4 && offsetof(struct pollfd, revents) == 6,
                   "pollfd must match the shared AArch64 ABI");
    _Static_assert(POLLIN == 1 && POLLPRI == 2 && POLLOUT == 4 &&
                   POLLERR == 8 && POLLHUP == 16 && POLLNVAL == 32,
                   "poll event bits must match the shared AArch64 ABI");
    if (count < 0 || count > 128)
        return -22;

    int timeout = -1;
    if (interval != NULL) {
        const int64_t seconds = interval->tv_sec;
        const int64_t nanos = interval->tv_nsec;
        if (seconds < 0 || seconds > INT_MAX / 1000 || nanos < 0 || nanos >= 1000000000)
            return -22;
        // poll takes milliseconds. Round up so an interval never expires early.
        const int64_t millis = seconds * 1000 + (nanos + 999999) / 1000000;
        if (millis > INT_MAX)
            return -22;
        timeout = (int)millis;
    }
    return status(poll(descriptors, (nfds_t)count, timeout));
}

static int runtime_signal(int signal)
{
    switch (signal) {
    case SIGBUS: return 7;
    case SIGUSR1: return 10;
    case SIGUSR2: return 12;
    case SIGCHLD: return 17;
    case SIGCONT: return 18;
    case SIGSTOP: return 19;
    case SIGTSTP: return 20;
    case SIGURG: return 23;
    case SIGIO: return 29;
    case SIGSYS: return 31;
    default: return signal;
    }
}

static int64_t wait_for_child(pid_t child, int *result, int64_t flags)
{
    if (flags != 0 && flags != 1)
        return -22;
    int native_status = 0;
    const pid_t waited = waitpid(child, &native_status, flags ? WNOHANG : 0);
    if (waited > 0) {
        if (WIFEXITED(native_status))
            *result = WEXITSTATUS(native_status) << 8;
        else if (WIFSIGNALED(native_status))
            *result = runtime_signal(WTERMSIG(native_status));
        else
            *result = native_status;
    }
    return status(waited);
}

static int64_t executable_path(char *output, size_t capacity)
{
    if (capacity == 0)
        return -22;
#if defined(__APPLE__)
    const int size = aila_darwin_executable(output, capacity);
    return size < 0 ? linux_error() : size + 1;
#else
    char image[4096];
    const ssize_t read_size = readlink("/proc/self/exe", image, sizeof(image));
    if (read_size < 0)
        return linux_error();
    if ((size_t)read_size >= sizeof(image))
        return -36;
    image[read_size] = '\0';
    const int size = aila_resolve_host_path(image, output, capacity);
    return size < 0 ? linux_error() : size + 1;
#endif
}

#if defined(AILA_DARWIN_FFI)
static int64_t ffi_call(int64_t operation, int64_t first, int64_t second, int64_t *core)
{
    // Darwin executables already use libc to exit and run registered finalizers.
    if (operation == AILA_FFI_EXIT)
        exit((int)first);

    static _Atomic(aila_ffi_dispatch_fn) loaded_bridge;
    aila_ffi_dispatch_fn bridge = atomic_load_explicit(&loaded_bridge, memory_order_acquire);
    if (bridge == NULL) {
        static const char library[] = "libaila-ffi.dylib";
        char path[4096];
        if (executable_path(path, sizeof(path)) < 0)
            return -2;
        char *leaf = strrchr(path, '/');
        if (leaf == NULL || (size_t)(leaf + 1 - path) + sizeof(library) > sizeof(path))
            return -36;
        memcpy(leaf + 1, library, sizeof(library));
        void *handle = dlopen(path, RTLD_NOW | RTLD_LOCAL);
        if (handle == NULL)
            return -2;
        bridge = (aila_ffi_dispatch_fn)dlsym(handle, "aila_ffi_dispatch");
        if (bridge == NULL) {
            dlclose(handle);
            return -2;
        }
        aila_ffi_dispatch_fn previous = NULL;
        if (!atomic_compare_exchange_strong_explicit(&loaded_bridge, &previous, bridge,
                                                     memory_order_acq_rel, memory_order_acquire)) {
            dlclose(handle);
            bridge = previous;
        }
    }
    return bridge(operation, first, second, core);
}
#endif

// Entry for the Aila machine-code bridge. Only operations used by the
// shared runtime are translated, with errors in its Linux-compatible form.
int64_t aila_darwin_syscall(int64_t a, int64_t b, int64_t c, int64_t d,
                             int64_t e, int64_t f, int64_t number)
{
    switch (number) {
    case 17: {
        char *path = (void *)(intptr_t)a;
        if (getcwd(path, (size_t)b) == NULL) return linux_error();
        return (int64_t)strlen(path) + 1;
    }
    case 24:
        if (c != 0 || a == b) return -22;
        return status(dup2((int)a, (int)b));
    case 25:
        return descriptor_control((int)a, b, c);
    case 32:
        if (b != 2 && b != 6) return -22;
        return status(flock((int)a, b == 2 ? LOCK_EX : LOCK_EX | LOCK_NB));
    case 34:
        return status(mkdirat(directory_fd(a), (const char *)(intptr_t)b, (mode_t)c));
    case 35:
        return unlink_path(directory_fd(a), (const char *)(intptr_t)b, c);
    case 36:
        return status(symlinkat((const char *)(intptr_t)a, directory_fd(b), (const char *)(intptr_t)c));
    case 38: // renameat from the shared emitter
    case 276: // renameat2 with flags zero from the reference compiler
        if (number == 276 && e) return -22;
        return status(renameat(directory_fd(a), (const char *)(intptr_t)b,
                               directory_fd(c), (const char *)(intptr_t)d));
    case 46:
        return status(ftruncate((int)a, (off_t)b));
    case 49:
        return status(chdir((const char *)(intptr_t)a));
    case 52:
        return status(fchmod((int)a, (mode_t)b));
    case 56:
        return open_path(a, (const char *)(intptr_t)b, c, (mode_t)d);
    case 57: {
        lock_flag(&directory_lock);
        close_directory((int)a);
        const int64_t result = status(close((int)a));
        atomic_flag_clear_explicit(&directory_lock, memory_order_release);
        return result;
    }
    case 59:
        return open_pipe((int *)(intptr_t)a, b);
    case 61: {
        lock_flag(&directory_lock);
        const int64_t result = read_directory((int)a, (void *)(intptr_t)b, (size_t)c);
        atomic_flag_clear_explicit(&directory_lock, memory_order_release);
        return result;
    }
    case 63:
        return status(read((int)a, (void *)(intptr_t)b, (size_t)c));
    case 64:
        return status(write((int)a, (const void *)(intptr_t)b, (size_t)c));
    case 67:
        return status(pread((int)a, (void *)(intptr_t)b, (size_t)c, (off_t)d));
    case 73:
        if (d != 0) return -22; // runtime requests the current signal mask
        return wait_for_descriptors((struct pollfd *)(intptr_t)a, b,
                                    (const struct timespec *)(intptr_t)c);
    case 78:
        return status(readlinkat(directory_fd(a), (const char *)(intptr_t)b, (char *)(intptr_t)c, (size_t)d));
    case 79: {
        struct stat info;
        const int linux_nofollow = 0x100;
        if (d != 0 && d != linux_nofollow) return -22;
        const int flags = d == linux_nofollow ? AT_SYMLINK_NOFOLLOW : 0;
        if (fstatat(directory_fd(a), (const char *)(intptr_t)b, &info, flags) < 0) return linux_error();
        copy_stat(&info, (void *)(intptr_t)c);
        return 0;
    }
    case 80: {
        struct stat info;
        if (fstat((int)a, &info) < 0) return linux_error();
        copy_stat(&info, (void *)(intptr_t)b);
        return 0;
    }
    case 82:
        return status(fsync((int)a));
    case 93:
        _exit((int)a); // child setup failed after fork
    case 94:
        exit((int)a);
    case 98:
        return aila_darwin_wait_word((const void *)(intptr_t)a, b, c,
                                     (const struct timespec *)(intptr_t)d);
    case 101:
        return status(nanosleep((const struct timespec *)(intptr_t)a, NULL));
    case 113:
        if (a != 0 && a != 1) return -22;
        return status(clock_gettime(a ? CLOCK_MONOTONIC : CLOCK_REALTIME, (struct timespec *)(intptr_t)b));
    case 129:
        return status(kill((pid_t)a, (int)b));
    case 154:
        return status(setpgid((pid_t)a, (pid_t)b));
    case 172:
        return getpid();
    case 215:
        return status(munmap((void *)(intptr_t)a, (size_t)b));
    case 216:
        if (d != 1) return -22;
        return grow_buffer((void *)(intptr_t)a, (size_t)b, (size_t)c);
    case 220:
        if (a != 17 || b || c || d || e) return -22;
        return fork_command();
    case 221:
        return status(execve((const char *)(intptr_t)a, (char *const *)(intptr_t)b, (char *const *)(intptr_t)c));
    case 222:
        if (a || c != 3 || d != 0x22 || e != -1 || f) return -22;
        return map_buffer((size_t)b);
    case 260:
        if (d != 0) return -22; // no rusage requested
        return wait_for_child((pid_t)a, (int *)(intptr_t)b, c);
    case 278: { // getrandom via getentropy
        if (b < 0 || c != 0) return -22;
        const size_t count = b > 256 ? 256 : (size_t)b;
        if (getentropy((void *)(intptr_t)a, count) < 0) return linux_error();
        return (int64_t)count;
    }
    case 437:
        return open_scoped_directory((int)a, (const char *)(intptr_t)b,
                                     (const struct arm64_open_how *)(intptr_t)c, (size_t)d);
    case 1001: // Portable executable location on the Darwin backend.
        return executable_path((char *)(intptr_t)a, (size_t)b);
    case 1003: {
        const int size = aila_resolve_host_path((const char *)(intptr_t)a, (char *)(intptr_t)b, (size_t)c);
        return size < 0 ? linux_error() : size + 1;
    }
    case 1004:
        return aila_darwin_start_worker((uintptr_t)a, (void *)(intptr_t)b,
                                        (void *)(intptr_t)c, (uintptr_t *)(intptr_t)d);
    case 1005:
        return aila_darwin_wait_worker((uintptr_t)a);
    case 1006:
        return aila_darwin_retire_worker((uintptr_t)a);
#if defined(AILA_DARWIN_FFI)
    case 1002:
        return ffi_call(a, b, c, (int64_t *)(intptr_t)d);
#endif
    default:
        return aila_darwin_socket_call(a, b, c, d, e, f, number);
    }
}

int main(int argc, char **argv, char **envp)
{
    const size_t workspace_size = 65536 + (size_t)1048576 * 8 + 8 * 4096 + 0x2800000;
    const int64_t workspace = map_buffer(workspace_size);
    if (workspace < 0) {
        fputs("cannot allocate the Aila workspace\n", stderr);
        return 2;
    }

    size_t environment = 0;
    while (envp[environment] != NULL)
        environment++;
    uintptr_t *arguments = calloc((size_t)argc + environment + 3, sizeof(*arguments));
    if (arguments == NULL) {
        fputs("cannot allocate the Aila argument table\n", stderr);
        return 2;
    }
    arguments[0] = (uintptr_t)argc;
    for (int index = 0; index < argc; index++)
        arguments[index + 1] = (uintptr_t)argv[index];
    for (size_t index = 0; index < environment; index++)
        arguments[(size_t)argc + 2 + index] = (uintptr_t)envp[index];
    _Alignas(16) unsigned char bootstrap_stack[4096];
    aila_darwin_start(arguments, (void *)(intptr_t)workspace,
                      bootstrap_stack + sizeof(bootstrap_stack));
}
