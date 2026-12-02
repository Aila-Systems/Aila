#if defined(__APPLE__)
#define _DARWIN_C_SOURCE
#else
#define _GNU_SOURCE
#endif

#include "darwin-runtime.h"

#include <fcntl.h>
#include <net/if.h>
#include <netinet/in.h>
#include <stdbool.h>
#include <stddef.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/uio.h>
#include <sys/un.h>
#include <unistd.h>

// Host calls enter with the shared AArch64 Linux socket ABI.
enum {
    linux_unix = 1,
    linux_ipv4 = 2,
    linux_ipv6 = 10,
    linux_stream = 1,
    linux_datagram = 2,
    linux_nonblocking_cloexec = 0x80800,
    linux_msg_trunc = 0x20,
    linux_msg_nosignal = 0x4000,
    linux_sol_socket = 1,
    linux_so_error = 4,
    linux_bind_to_device = 25,
    portable_interface_name_capacity = 16,
    linux_ipproto_ipv6 = 41,
    linux_ipv6_v6only = 26,
    ipv4_address_size = 16,
    ipv6_address_size = 28,
    unix_path_offset = 2,
    darwin_unix_path_capacity = 104
};

union host_socket_address {
    struct sockaddr address;
    struct sockaddr_storage storage;
    struct sockaddr_un local;
};

_Static_assert(sizeof(struct sockaddr_in) == ipv4_address_size &&
               offsetof(struct sockaddr_in, sin_port) == 2 &&
               offsetof(struct sockaddr_in, sin_addr) == 4,
               "unexpected IPv4 socket address layout");
_Static_assert(sizeof(struct sockaddr_in6) == ipv6_address_size &&
               offsetof(struct sockaddr_in6, sin6_port) == 2 &&
               offsetof(struct sockaddr_in6, sin6_flowinfo) == 4 &&
               offsetof(struct sockaddr_in6, sin6_addr) == 8 &&
               offsetof(struct sockaddr_in6, sin6_scope_id) == 24,
               "unexpected IPv6 socket address layout");
_Static_assert(offsetof(struct sockaddr_un, sun_path) == unix_path_offset &&
               sizeof(((struct sockaddr_un *)0)->sun_path) >= darwin_unix_path_capacity,
               "unexpected Unix socket address layout");

static int host_socket_family(int64_t family)
{
    switch (family) {
    case linux_unix: return AF_UNIX;
    case linux_ipv4: return AF_INET;
    case linux_ipv6: return AF_INET6;
    default: return -97;
    }
}

static int64_t configure_socket(int fd)
{
    if (fd < 0)
        return linux_error();
    if (fcntl(fd, F_SETFD, FD_CLOEXEC) == 0 && fcntl(fd, F_SETFL, O_NONBLOCK) == 0)
        return fd;
    const int error = linux_error();
    close(fd);
    return error;
}

static int64_t open_socket(int64_t family, int64_t flags, int64_t protocol)
{
    if (protocol != 0)
        return -22;
    const int host_family = host_socket_family(family);
    if (host_family < 0)
        return host_family;
    int type;
    if (flags == (linux_nonblocking_cloexec | linux_stream))
        type = SOCK_STREAM;
    else if (flags == (linux_nonblocking_cloexec | linux_datagram))
        type = SOCK_DGRAM;
    else
        return -22;
    aila_lock_descriptors();
    const int64_t result = configure_socket(socket(host_family, type, 0));
    aila_unlock_descriptors();
    return result;
}

static int read_endpoint(const void *input, int64_t size, union host_socket_address *host)
{
    if (size < (int64_t)sizeof(uint16_t))
        return -22;
    uint16_t family;
    memcpy(&family, input, sizeof(family));
    const int native_family = host_socket_family(family);
    if (native_family < 0)
        return native_family;
    if ((family == linux_ipv4 && size != ipv4_address_size) ||
        (family == linux_ipv6 && size != ipv6_address_size))
        return -22;
    if (family == linux_unix) {
        if (size < unix_path_offset + 2)
            return -22;
        if (size > unix_path_offset + darwin_unix_path_capacity)
            return -36;
        const char *path = (const char *)input + unix_path_offset;
        if (memchr(path, '\0', (size_t)size - unix_path_offset) != (const char *)input + size - 1)
            return -22;
    }

    memcpy(host, input, (size_t)size);
    host->address.sa_family = native_family;
#if defined(__APPLE__)
    host->address.sa_len = (uint8_t)size;
#endif
    return 0;
}

static int64_t endpoint_call(int fd, const void *input, int64_t size, bool connect_socket)
{
    union host_socket_address host = {0};
    const int converted = read_endpoint(input, size, &host);
    if (converted < 0)
        return converted;
    if (connect_socket)
        return status(connect(fd, &host.address, (socklen_t)size));
    return status(bind(fd, &host.address, (socklen_t)size));
}

static int write_ip_endpoint(union host_socket_address *host, socklen_t size,
                             void *output, uint32_t *capacity)
{
    uint16_t family;
    switch (host->address.sa_family) {
    case AF_INET: family = linux_ipv4; break;
    case AF_INET6: family = linux_ipv6; break;
    default: return -97;
    }
    if (size != (family == linux_ipv4 ? ipv4_address_size : ipv6_address_size))
        return -5;
    // Darwin places the length and family in single bytes. The emitter
    // expects a 16-bit family followed by the same port and address fields.
    memcpy(host, &family, sizeof(family));
    const size_t copied = size < *capacity ? size : *capacity;
    memcpy(output, host, copied);
    *capacity = size;
    return 0;
}

static int64_t local_endpoint(int fd, void *output, uint32_t *capacity)
{
    union host_socket_address host = {0};
    socklen_t size = sizeof(host);
    if (getsockname(fd, &host.address, &size) < 0)
        return linux_error();
    return write_ip_endpoint(&host, size, output, capacity);
}

static int64_t pending_socket_error(int fd, int *output, uint32_t *capacity)
{
    if (*capacity < sizeof(*output))
        return -22;
    int error = 0;
    socklen_t size = sizeof(error);
    if (getsockopt(fd, SOL_SOCKET, SO_ERROR, &error, &size) < 0)
        return linux_error();
    if (size != sizeof(error))
        return -5;
    *output = aila_linux_errno(error);
    *capacity = size;
    return 0;
}

static int64_t send_datagram(int fd, const void *data, size_t count, const void *address, int64_t length)
{
    if (address == NULL) {
        if (length != 0)
            return -22;
        return status(send(fd, data, count, MSG_NOSIGNAL));
    }
    union host_socket_address host = {0};
    const int converted = read_endpoint(address, length, &host);
    if (converted < 0)
        return converted;
    return status(sendto(fd, data, count, MSG_NOSIGNAL, &host.address, (socklen_t)length));
}

static int64_t bind_device(int fd, const char *name, int64_t length)
{
    if (length < 2 || length > portable_interface_name_capacity ||
        memchr(name, '\0', (size_t)length) != name + length - 1)
        return -22;
#if defined(__APPLE__)
    errno = 0;
    unsigned int index = if_nametoindex(name);
    if (index == 0)
        return errno == 0 || errno == ENXIO ? -ENODEV : linux_error();
    int result = setsockopt(fd, IPPROTO_IP, IP_BOUND_IF, &index, sizeof(index));
    if (result < 0 && errno == ENXIO)
        return -ENODEV; // The interface disappeared between lookup and setsockopt.
    return status(result);
#else
    return status(setsockopt(fd, SOL_SOCKET, SO_BINDTODEVICE, name, (socklen_t)length));
#endif
}

static int64_t receive_datagram(int fd, void *output, size_t count, void *address, uint32_t *capacity)
{
    // The full UDP length is needed even when the caller only wants a prefix.
    // Read one packet into two spans so a concurrent reader cannot change
    // the packet between a length probe and the actual receive.
    unsigned char discarded[UINT16_MAX];
    if (count > sizeof(discarded))
        return -22;
    struct iovec pieces[] = {
        { .iov_base = output, .iov_len = count },
        { .iov_base = discarded, .iov_len = sizeof(discarded) - count }
    };
    union host_socket_address host = {0};
    struct msghdr packet = { .msg_iov = pieces, .msg_iovlen = 2 };
    if (address != NULL) {
        packet.msg_name = &host.address;
        packet.msg_namelen = sizeof(host);
    }
    const ssize_t received = recvmsg(fd, &packet, 0);
    if (received < 0)
        return linux_error();
    if ((packet.msg_flags & MSG_TRUNC) != 0)
        return -90;
    if (address != NULL) {
        const int converted = write_ip_endpoint(&host, packet.msg_namelen, address, capacity);
        if (converted < 0)
            return converted;
    }
    return received;
}

int64_t aila_darwin_socket_call(int64_t a, int64_t b, int64_t c, int64_t d,
                               int64_t e, int64_t f, int64_t service)
{
    const int fd = (int)a;
    switch (service) {
    case 198: // socket
        return open_socket(a, b, c);
    case 200: // bind
    case 203: // connect
        return endpoint_call(fd, (const void *)(intptr_t)b, c, service == 203);
    case 201: // listen
        return status(listen(fd, (int)b));
    case 204: // getsockname
        return local_endpoint(fd, (void *)(intptr_t)b, (uint32_t *)(intptr_t)c);
    case 206: // sendto
        if (d != linux_msg_nosignal) return -22;
        return send_datagram(fd, (const void *)(intptr_t)b, (size_t)c, (const void *)(intptr_t)e, f);
    case 207: // recvfrom
        if ((e == 0) != (f == 0)) return -22;
        if (d == linux_msg_trunc)
            return receive_datagram(fd, (void *)(intptr_t)b, (size_t)c, (void *)(intptr_t)e, (uint32_t *)(intptr_t)f);
        if (d == 0 && e == 0) return status(recv(fd, (void *)(intptr_t)b, (size_t)c, 0));
        return -22;
    case 208: // setsockopt
        if (b == linux_sol_socket && c == linux_bind_to_device) return bind_device(fd, (const char *)(intptr_t)d, e);
        if (b != linux_ipproto_ipv6 || c != linux_ipv6_v6only || e != sizeof(int)) return -22;
        return status(setsockopt(fd, IPPROTO_IPV6, IPV6_V6ONLY, (const void *)(intptr_t)d, sizeof(int)));
    case 209: // getsockopt
        if (b != linux_sol_socket || c != linux_so_error) return -22;
        return pending_socket_error(fd, (int *)(intptr_t)d, (uint32_t *)(intptr_t)e);
    case 210: // shutdown
        if (b != 1) return -22;
        return status(shutdown(fd, SHUT_WR));
    case 242: { // accept4
        if (b != 0 || c != 0 || d != linux_nonblocking_cloexec) return -22;
        aila_lock_descriptors();
        const int64_t result = configure_socket(accept(fd, NULL, NULL));
        aila_unlock_descriptors();
        return result;
    }
    default:
        return -38;
    }
}
