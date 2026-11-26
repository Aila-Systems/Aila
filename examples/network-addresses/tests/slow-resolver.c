#define _POSIX_C_SOURCE 200809L
#include <netdb.h>
#include <time.h>

int getaddrinfo(const char *name, const char *service, const struct addrinfo *hints, struct addrinfo **result)
{
    (void)name;
    (void)service;
    (void)hints;
    *result = NULL;
    const struct timespec wait = { 0, 500000000 };
    nanosleep(&wait, NULL);
    return EAI_AGAIN;
}
