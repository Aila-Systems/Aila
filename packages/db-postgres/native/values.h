#include "../../db-native/native/wire.h"

#include <float.h>
#include <limits.h>
#include <math.h>
#include <stdlib.h>

/* Built-in PostgreSQL type identifiers from the server's pg_type catalog. */
enum PgType {
    PG_BOOL = 16, PG_BYTEA = 17, PG_INT8 = 20, PG_INT2 = 21, PG_INT4 = 23, PG_TEXT = 25,
    PG_FLOAT4 = 700, PG_FLOAT8 = 701, PG_CHAR = 1042, PG_VARCHAR = 1043
};

struct PgParameters {
    const char **values;
    int *lengths;
    int *formats;
    uint8_t (*scalars)[8];
};

static void pg_store_big_endian(uint8_t *bytes, uint64_t bits, int count)
{
    for (int position = count - 1; position >= 0; --position) {
        bytes[position] = (uint8_t)bits;
        bits >>= 8;
    }
}

static uint64_t pg_load_big_endian(const char *bytes, int count)
{
    uint64_t bits = 0;
    for (int position = 0; position < count; ++position) bits = bits << 8 | (uint8_t)bytes[position];
    return bits;
}

static void pg_free_parameters(struct PgParameters *bound)
{
    free(bound->values);
    free(bound->lengths);
    free(bound->formats);
    free(bound->scalars);
}

static int pg_scalar_parameter(Oid type, const struct DbCell *value, uint8_t *target)
{
    uint64_t bits;
    int width;
    switch (type) {
    case PG_BOOL:
        if (value->kind != DB_BOOL) return 0;
        bits = (uint64_t)value->integer;
        width = 1;
        break;
    case PG_INT2:
        if (value->kind != DB_INTEGER || value->integer < INT16_MIN || value->integer > INT16_MAX) return 0;
        bits = (uint64_t)value->integer;
        width = 2;
        break;
    case PG_INT4:
        if (value->kind != DB_INTEGER || value->integer < INT32_MIN || value->integer > INT32_MAX) return 0;
        bits = (uint64_t)value->integer;
        width = 4;
        break;
    case PG_INT8:
        if (value->kind != DB_INTEGER) return 0;
        bits = (uint64_t)value->integer;
        width = 8;
        break;
    case PG_FLOAT4: {
        if (value->kind != DB_FLOAT || (isfinite(value->number) && fabs(value->number) > FLT_MAX) ||
            (double)(float)value->number != value->number) return 0;
        const float narrowed = (float)value->number;
        uint32_t float_bits;
        memcpy(&float_bits, &narrowed, sizeof(float_bits));
        bits = float_bits;
        width = 4;
        break;
    }
    case PG_FLOAT8:
        if (value->kind != DB_FLOAT) return 0;
        memcpy(&bits, &value->number, sizeof(bits));
        width = 8;
        break;
    default: return 0;
    }
    pg_store_big_endian(target, bits, width);
    return width;
}

static enum DbStatus pg_bind(struct DbReader *input, PGresult *metadata, struct PgParameters *bound)
{
    const int count = PQnparams(metadata);
    uint32_t payload_count;
    if (!db_read_u32(input, &payload_count) || payload_count != (uint32_t)count || payload_count > input->left) {
        return DB_BIND_OR_TYPE;
    }
    if (count != 0) {
        bound->values = calloc((size_t)count, sizeof(*bound->values));
        bound->lengths = calloc((size_t)count, sizeof(*bound->lengths));
        bound->formats = calloc((size_t)count, sizeof(*bound->formats));
        bound->scalars = calloc((size_t)count, sizeof(*bound->scalars));
        if (bound->values == NULL || bound->lengths == NULL || bound->formats == NULL || bound->scalars == NULL) {
            return DB_CAPACITY;
        }
    }
    for (int index = 0; index < count; ++index) {
        struct DbCell value = {0};
        if (!db_read_value(input, &value)) return DB_BIND_OR_TYPE;
        bound->formats[index] = 1;
        if (value.kind == DB_NULL) continue;
        const Oid type = PQparamtype(metadata, index);
        const bool textual = type == PG_TEXT || type == PG_VARCHAR || type == PG_CHAR;
        if (type == PG_BYTEA || textual) {
            const int expected = textual ? DB_TEXT : DB_BYTES;
            if (value.kind != expected || (textual && memchr(value.data.data, 0, value.data.length) != NULL)) {
                return DB_BIND_OR_TYPE;
            }
            if (value.data.length > INT_MAX) return DB_CAPACITY;
            bound->values[index] = (const char *)value.data.data;
            bound->lengths[index] = (int)value.data.length;
        } else {
            const int width = pg_scalar_parameter(type, &value, bound->scalars[index]);
            if (width == 0) return DB_BIND_OR_TYPE;
            bound->values[index] = (const char *)bound->scalars[index];
            bound->lengths[index] = width;
        }
    }
    return input->left == 0 ? DB_SUCCESS : DB_BIND_OR_TYPE;
}

static bool pg_column(const PGresult *result, int column, struct DbCell *value)
{
    if (PQgetisnull(result, 0, column)) {
        value->kind = DB_NULL;
        return true;
    }
    if (PQfformat(result, column) != 1) return false;
    const int length = PQgetlength(result, 0, column);
    const char *data = PQgetvalue(result, 0, column);
    const Oid type = PQftype(result, column);
    switch (type) {
    case PG_BOOL:
        if (length != 1 || (data[0] != 0 && data[0] != 1)) return false;
        value->kind = DB_BOOL;
        value->integer = data[0];
        return true;
    case PG_INT2: case PG_INT4: case PG_INT8: {
        const int width = type == PG_INT2 ? 2 : type == PG_INT4 ? 4 : 8;
        if (length != width) return false;
        uint64_t bits = pg_load_big_endian(data, width);
        if (width < 8 && ((uint8_t)data[0] & 0x80) != 0) bits |= UINT64_MAX << (8 * width);
        value->kind = DB_INTEGER;
        memcpy(&value->integer, &bits, sizeof(bits));
        return true;
    }
    case PG_FLOAT4: {
        if (length != 4) return false;
        const uint32_t bits = (uint32_t)pg_load_big_endian(data, 4);
        float number;
        memcpy(&number, &bits, sizeof(bits));
        value->kind = DB_FLOAT;
        value->number = number;
        return true;
    }
    case PG_FLOAT8: {
        if (length != 8) return false;
        const uint64_t bits = pg_load_big_endian(data, 8);
        value->kind = DB_FLOAT;
        memcpy(&value->number, &bits, sizeof(bits));
        return true;
    }
    case PG_TEXT: case PG_VARCHAR: case PG_CHAR: case PG_BYTEA:
        value->kind = type == PG_BYTEA ? DB_BYTES : DB_TEXT;
        value->data = (struct DbSpan){(const uint8_t *)data, (uint32_t)length};
        return true;
    default:
        return false;
    }
}

static enum DbStatus pg_write_row(const PGresult *result, struct DbWriter *output)
{
    const int columns = PQnfields(result);
    if (!db_write_u32(output, (uint32_t)columns)) return DB_CAPACITY;
    for (int column = 0; column < columns; ++column) {
        struct DbCell value;
        if (!pg_column(result, column, &value)) return DB_BIND_OR_TYPE;
        if (!db_write_value(output, &value)) return DB_CAPACITY;
    }
    return DB_SUCCESS;
}
