#include "../../db-native/native/wire.h"

#include <limits.h>
#include <math.h>
#include <stdlib.h>

struct MyParameters {
    MYSQL_BIND *bindings;
    struct DbCell *cells;
};

struct MyColumn {
    int kind;
    uint64_t integer;
    double number;
    unsigned long length;
    uint8_t placeholder;
    bool unsigned_value;
    bool is_null;
    bool truncated;
};

struct MyColumns {
    MYSQL_BIND *bindings;
    struct MyColumn *cells;
    unsigned count;
};

static void my_free_parameters(struct MyParameters *parameters)
{
    free(parameters->bindings);
    free(parameters->cells);
}

static enum DbStatus my_read_parameters(struct DbReader *input, MYSQL_STMT *statement, struct MyParameters *out)
{
    uint32_t count;
    if (!db_read_u32(input, &count) || count != mysql_stmt_param_count(statement) || count > input->left) {
        return DB_BIND_OR_TYPE;
    }
    if (count != 0) {
        out->bindings = calloc(count, sizeof(*out->bindings));
        out->cells = calloc(count, sizeof(*out->cells));
        if (out->bindings == NULL || out->cells == NULL) return DB_CAPACITY;
    }
    for (uint32_t slot = 0; slot < count; ++slot) {
        struct DbCell *cell = &out->cells[slot];
        MYSQL_BIND *binding = &out->bindings[slot];
        if (!db_read_value(input, cell)) return DB_BIND_OR_TYPE;
        switch (cell->kind) {
        case DB_NULL:
            binding->buffer_type = MYSQL_TYPE_NULL;
            break;
        case DB_BOOL: case DB_INTEGER:
            binding->buffer_type = MYSQL_TYPE_LONGLONG;
            binding->buffer = &cell->integer;
            break;
        case DB_FLOAT:
            if (!isfinite(cell->number)) return DB_BIND_OR_TYPE;
            binding->buffer_type = MYSQL_TYPE_DOUBLE;
            binding->buffer = &cell->number;
            break;
        case DB_TEXT: case DB_BYTES:
            binding->buffer_type = cell->kind == DB_TEXT ? MYSQL_TYPE_STRING : MYSQL_TYPE_BLOB;
            binding->buffer = (void *)cell->data.data;
            binding->buffer_length = cell->data.length;
            break;
        default:
            return DB_BIND_OR_TYPE;
        }
    }
    return input->left == 0 ? DB_SUCCESS : DB_BIND_OR_TYPE;
}

static void my_free_columns(struct MyColumns *columns)
{
    free(columns->bindings);
    free(columns->cells);
    *columns = (struct MyColumns){0};
}

static int my_column_kind(const MYSQL_FIELD *field)
{
    enum { MYSQL_BINARY_CHARSET = 63 };
    switch (field->type) {
    case MYSQL_TYPE_TINY:
        /* BOOLEAN has no distinct type code in MySQL's result metadata. */
        return field->length == 1 && (field->flags & UNSIGNED_FLAG) == 0 ? DB_BOOL : DB_INTEGER;
    case MYSQL_TYPE_SHORT: case MYSQL_TYPE_LONG: case MYSQL_TYPE_INT24: case MYSQL_TYPE_LONGLONG:
        return DB_INTEGER;
    case MYSQL_TYPE_FLOAT: case MYSQL_TYPE_DOUBLE:
        return DB_FLOAT;
    case MYSQL_TYPE_VARCHAR: case MYSQL_TYPE_VAR_STRING: case MYSQL_TYPE_STRING:
    case MYSQL_TYPE_TINY_BLOB: case MYSQL_TYPE_BLOB: case MYSQL_TYPE_MEDIUM_BLOB: case MYSQL_TYPE_LONG_BLOB:
        return field->charsetnr == MYSQL_BINARY_CHARSET ? DB_BYTES : DB_TEXT;
    default:
        return -1;
    }
}

static enum DbStatus my_read_metadata(MYSQL_RES *metadata, struct MyColumns *result)
{
    result->count = mysql_num_fields(metadata);
    if (result->count == 0) return DB_BIND_OR_TYPE;
    result->bindings = calloc(result->count, sizeof(*result->bindings));
    result->cells = calloc(result->count, sizeof(*result->cells));
    if (result->bindings == NULL || result->cells == NULL) {
        my_free_columns(result);
        return DB_CAPACITY;
    }
    const MYSQL_FIELD *fields = mysql_fetch_fields(metadata);
    for (unsigned index = 0; index < result->count; ++index) {
        struct MyColumn *column = &result->cells[index];
        MYSQL_BIND *binding = &result->bindings[index];
        column->kind = my_column_kind(&fields[index]);
        binding->is_null = &column->is_null;
        binding->length = &column->length;
        binding->error = &column->truncated;
        switch (column->kind) {
        case DB_BOOL: case DB_INTEGER:
            column->unsigned_value = (fields[index].flags & UNSIGNED_FLAG) != 0;
            binding->buffer_type = MYSQL_TYPE_LONGLONG;
            binding->buffer = &column->integer;
            binding->is_unsigned = column->unsigned_value;
            break;
        case DB_FLOAT:
            binding->buffer_type = MYSQL_TYPE_DOUBLE;
            binding->buffer = &column->number;
            break;
        default:
            /* A zero-length buffer determines the full length or NULL status. */
            binding->buffer_type = MYSQL_TYPE_BLOB;
            binding->buffer = &column->placeholder;
            break;
        }
    }
    return DB_SUCCESS;
}

static enum DbStatus my_write_span(MYSQL_STMT *stmt, unsigned index, const struct MyColumn *column, struct DbWriter *output)
{
    if (column->length > UINT32_MAX || !db_write_byte(output, (uint8_t)column->kind) ||
        !db_write_u32(output, (uint32_t)column->length)) return DB_CAPACITY;
    if (column->length == 0) return DB_SUCCESS;
    uint8_t *destination = db_reserve(output, column->length);
    if (destination == NULL) return DB_CAPACITY;
    unsigned long length = 0;
    bool truncated = false;
    MYSQL_BIND binding = {
        .buffer_type = MYSQL_TYPE_BLOB, .buffer = destination, .buffer_length = column->length,
        .length = &length, .error = &truncated,
    };
    if (mysql_stmt_fetch_column(stmt, &binding, index, 0) != 0) return DB_DRIVER;
    return length == column->length && !truncated ? DB_SUCCESS : DB_DRIVER;
}

static enum DbStatus my_write_row(MYSQL_STMT *stmt, const struct MyColumns *columns, struct DbWriter *output)
{
    if (!db_write_u32(output, columns->count)) return DB_CAPACITY;
    for (unsigned index = 0; index < columns->count; ++index) {
        const struct MyColumn *column = &columns->cells[index];
        struct DbCell value = {.kind = DB_NULL};
        if (!column->is_null) {
            value.kind = column->kind;
            if (value.kind == DB_TEXT || value.kind == DB_BYTES) {
                const enum DbStatus status = my_write_span(stmt, index, column, output);
                if (status != DB_SUCCESS) return status;
                continue;
            }
            if (column->truncated) return DB_BIND_OR_TYPE;
            switch (value.kind) {
            case DB_BOOL:
                if (column->integer > 1) return DB_BIND_OR_TYPE;
                value.integer = (int64_t)column->integer;
                break;
            case DB_INTEGER:
                if (column->unsigned_value && column->integer > INT64_MAX) return DB_BIND_OR_TYPE;
                memcpy(&value.integer, &column->integer, sizeof(value.integer));
                break;
            case DB_FLOAT:
                value.number = column->number;
                break;
            default:
                return DB_BIND_OR_TYPE;
            }
        }
        if (!db_write_value(output, &value)) return DB_CAPACITY;
    }
    return DB_SUCCESS;
}
