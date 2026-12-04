#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

enum operation { OPEN = 1, CLOSE, BEGIN, COMMIT, ROLLBACK, PREPARE, RELEASE, EXECUTE, QUERY, NEXT, FINISH };
enum response { EMPTY, HANDLE, AFFECTED, ROW, CONSTRAINT, INVALID_STATE, TIMEOUT, CLEANUP_ERROR };
enum payload { NONE, LOCAL_CONFIG, VERIFIED_CONFIG, SQL, NESTED_SQL, FIRST_PARAM, SECOND_PARAM, CURSOR_MODE };

struct step {
    enum operation operation;
    enum payload payload;
    enum response response;
};

static const struct step steps[] = {
    {OPEN, LOCAL_CONFIG, HANDLE},
    {BEGIN, NONE, EMPTY},
    {PREPARE, NESTED_SQL, INVALID_STATE},
    {PREPARE, SQL, HANDLE},
    {EXECUTE, FIRST_PARAM, AFFECTED},
    {EXECUTE, SECOND_PARAM, AFFECTED},
    {QUERY, CURSOR_MODE, EMPTY}, {NEXT, NONE, EMPTY}, {FINISH, NONE, EMPTY},
    {QUERY, CURSOR_MODE, EMPTY}, {NEXT, NONE, ROW}, {EXECUTE, FIRST_PARAM, INVALID_STATE},
    {NEXT, NONE, EMPTY}, {FINISH, NONE, EMPTY},
    {QUERY, CURSOR_MODE, EMPTY}, {NEXT, NONE, ROW}, {FINISH, NONE, EMPTY},
    {QUERY, CURSOR_MODE, EMPTY}, {NEXT, NONE, ROW}, {NEXT, NONE, CONSTRAINT}, {FINISH, NONE, EMPTY},
    {QUERY, CURSOR_MODE, EMPTY}, {NEXT, NONE, ROW}, {FINISH, NONE, EMPTY},
    {RELEASE, NONE, EMPTY},
    {ROLLBACK, NONE, EMPTY},
    {BEGIN, NONE, EMPTY},
    {COMMIT, NONE, EMPTY},
    {CLOSE, NONE, EMPTY},

    {OPEN, LOCAL_CONFIG, HANDLE},
    {BEGIN, NONE, EMPTY},
    {PREPARE, SQL, HANDLE},
    {QUERY, CURSOR_MODE, EMPTY}, {NEXT, NONE, ROW}, {FINISH, NONE, EMPTY},
    {RELEASE, NONE, EMPTY},
    {ROLLBACK, NONE, EMPTY},
    {CLOSE, NONE, EMPTY},

    {OPEN, VERIFIED_CONFIG, HANDLE},
    {BEGIN, NONE, EMPTY},
    {COMMIT, NONE, TIMEOUT},
    {CLOSE, NONE, EMPTY},

    {OPEN, LOCAL_CONFIG, HANDLE},
    {PREPARE, SQL, HANDLE},
    {QUERY, CURSOR_MODE, EMPTY}, {NEXT, NONE, ROW}, {NEXT, NONE, CONSTRAINT},
    {FINISH, NONE, CLEANUP_ERROR}, {RELEASE, NONE, EMPTY},
    {CLOSE, NONE, EMPTY},

    {OPEN, LOCAL_CONFIG, HANDLE},
    {CLOSE, NONE, EMPTY},
};

static size_t position;
static int cursor_active;
static uint8_t session;
static const uint8_t statement = 42;

static int payload_matches(enum payload kind, const uint8_t *input, size_t size)
{
    const uint8_t local[] = {
        0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        2, 0, 0, 0, 'd', 'b', 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    };
    const uint8_t tcp[] = {
        1, 0x38, 0x15, 0, 0, 0, 0, 0, 0, 0x64, 0, 0, 0, 0, 0, 0, 0, 0xc8, 0, 0, 0, 0, 0, 0, 0,
        2, 0, 0, 0, 'd', 'b', 2, 0, 0, 0, 'd', 'b', 1, 0, 0, 0, 'u',
        6, 0, 0, 0, 's', 'e', 'c', 'r', 'e', 't', 2, 0, 0, 0, 'c', 'a',
    };
    const uint8_t sql[] = {4, 0, 0, 0, 'w', 'o', 'r', 'k'};
    const uint8_t nested_sql[] = {5, 0, 0, 0, 'B', 'E', 'G', 'I', 'N'};
    const uint8_t bound[] = {1, 0, 0, 0, 2, kind == FIRST_PARAM ? 1 : 2, 0, 0, 0, 0, 0, 0, 0};
    const uint8_t query[] = {1, 0, 0, 0, 0};
    const uint8_t *expected = NULL;
    size_t length = 0;
    switch (kind) {
    case NONE: return size == 0;
    case LOCAL_CONFIG: expected = local; length = sizeof(local); break;
    case VERIFIED_CONFIG: expected = tcp; length = sizeof(tcp); break;
    case SQL: expected = sql; length = sizeof(sql); break;
    case NESTED_SQL: expected = nested_sql; length = sizeof(nested_sql); break;
    case FIRST_PARAM:
    case SECOND_PARAM: expected = bound; length = sizeof(bound); break;
    case CURSOR_MODE: expected = query; length = sizeof(query); break;
    }
    return length == size && memcmp(input, expected, length) == 0;
}

int64_t aila_bytes_v1(const uint8_t *input, size_t size, uint8_t *output, size_t capacity)
{
    if (size < 18 || position >= sizeof(steps) / sizeof(*steps) || input[0] != 0x44) return -EINVAL;
    const struct step next = steps[position];
    if (input[1] != next.operation || !payload_matches(next.payload, input + 18, size - 18)) return -EPROTO;
    size_t required_session = next.operation == OPEN ? 0 : session;
    size_t required_statement = next.operation >= RELEASE ? statement : 0;
    if (input[2] != required_session || input[10] != required_statement) return -EPROTO;
    for (size_t byte = 3; byte < 10; ++byte) if (input[byte] || input[byte + 8]) return -EPROTO;
    if (cursor_active && next.operation != NEXT && next.operation != FINISH &&
        next.response != INVALID_STATE) return -EPROTO;
    if (next.operation == QUERY) cursor_active = 1;
    if (next.operation == FINISH) cursor_active = 0;
    ++position;
    if (next.operation == OPEN) ++session;

    const uint8_t empty[] = {0};
    const uint8_t integer[] = {
        0, next.response == AFFECTED ? 1 : next.operation == OPEN ? session : statement, 0, 0, 0, 0, 0, 0, 0,
    };
    const uint8_t row[] = {0, 1, 0, 0, 0, 2, 17, 0, 0, 0, 0, 0, 0, 0};
    const uint8_t constraint[] = {4, 1, 0x13, 0x08, 0, 0, 0, 0, 0, 0, 5, 0, 0, 0, '2', '3', '5', '0', '5'};
    const uint8_t invalid[] = {9, 0, 0, 0, 0, 0};
    const uint8_t timeout[] = {3, 0, 5, 0, 0, 0, '0', '8', '0', '0', '6'};
    const uint8_t cleanup[] = {12, 0, 0, 0, 0, 0};
    const uint8_t *reply = empty;
    size_t length = sizeof(empty);
    switch (next.response) {
    case EMPTY: break;
    case HANDLE:
    case AFFECTED: reply = integer; length = sizeof(integer); break;
    case ROW: reply = row; length = sizeof(row); break;
    case CONSTRAINT: reply = constraint; length = sizeof(constraint); break;
    case INVALID_STATE: reply = invalid; length = sizeof(invalid); break;
    case TIMEOUT: reply = timeout; length = sizeof(timeout); break;
    case CLEANUP_ERROR: reply = cleanup; length = sizeof(cleanup); break;
    }
    if (capacity < length) return -ENOSPC;
    memcpy(output, reply, length);
    return (int64_t)length;
}
