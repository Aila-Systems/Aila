#include <dlfcn.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>

typedef struct FcPattern FcPattern;
typedef struct hb_blob_t hb_blob_t;
typedef struct hb_face_t hb_face_t;
typedef struct hb_font_t hb_font_t;
typedef struct hb_buffer_t hb_buffer_t;

typedef struct {
    uint32_t codepoint, mask, cluster, reserved_one, reserved_two;
} hb_glyph_info_t;
typedef struct {
    int32_t x_advance, y_advance, x_offset, y_offset;
    uint32_t reserved;
} hb_glyph_position_t;
typedef struct { int32_t ascender, descender, line_gap; } hb_font_extents_t;

static struct {
    int (*fc_init)(void);
    FcPattern *(*fc_pattern_create)(void);
    int (*fc_pattern_add_string)(FcPattern *, const char *, const unsigned char *);
    int (*fc_pattern_add_integer)(FcPattern *, const char *, int);
    int (*fc_config_substitute)(void *, FcPattern *, int);
    void (*fc_default_substitute)(FcPattern *);
    FcPattern *(*fc_font_match)(void *, FcPattern *, int *);
    int (*fc_pattern_get_string)(const FcPattern *, const char *, int, unsigned char **);
    int (*fc_pattern_get_integer)(const FcPattern *, const char *, int, int *);
    void (*fc_pattern_destroy)(FcPattern *);
    hb_blob_t *(*hb_blob_create_from_file_or_fail)(const char *);
    void (*hb_blob_destroy)(hb_blob_t *);
    hb_face_t *(*hb_face_create)(hb_blob_t *, unsigned);
    void (*hb_face_destroy)(hb_face_t *);
    hb_font_t *(*hb_font_create)(hb_face_t *);
    void (*hb_font_destroy)(hb_font_t *);
    void (*hb_ot_font_set_funcs)(hb_font_t *);
    void (*hb_font_set_scale)(hb_font_t *, int, int);
    int (*hb_font_get_h_extents)(hb_font_t *, hb_font_extents_t *);
    hb_buffer_t *(*hb_buffer_create)(void);
    void (*hb_buffer_destroy)(hb_buffer_t *);
    void (*hb_buffer_add_utf8)(hb_buffer_t *, const char *, int, unsigned, int);
    void (*hb_buffer_guess_segment_properties)(hb_buffer_t *);
    void (*hb_shape)(hb_font_t *, hb_buffer_t *, const void *, unsigned);
    hb_glyph_info_t *(*hb_buffer_get_glyph_infos)(hb_buffer_t *, unsigned *);
    hb_glyph_position_t *(*hb_buffer_get_glyph_positions)(hb_buffer_t *, unsigned *);
} api;

static int loaded;

static int load_api(void)
{
    if (loaded) return loaded > 0;
    void *fontconfig = dlopen("libfontconfig.so.1", RTLD_NOW | RTLD_LOCAL);
    void *harfbuzz = dlopen("libharfbuzz.so.0", RTLD_NOW | RTLD_LOCAL);
    if (!fontconfig || !harfbuzz) { loaded = -1; return 0; }
#define LOAD(field, library, symbol) do { \
    api.field = dlsym(library, symbol); \
    if (!api.field) { loaded = -1; return 0; } \
} while (0)
    LOAD(fc_init, fontconfig, "FcInit");
    LOAD(fc_pattern_create, fontconfig, "FcPatternCreate");
    LOAD(fc_pattern_add_string, fontconfig, "FcPatternAddString");
    LOAD(fc_pattern_add_integer, fontconfig, "FcPatternAddInteger");
    LOAD(fc_config_substitute, fontconfig, "FcConfigSubstitute");
    LOAD(fc_default_substitute, fontconfig, "FcDefaultSubstitute");
    LOAD(fc_font_match, fontconfig, "FcFontMatch");
    LOAD(fc_pattern_get_string, fontconfig, "FcPatternGetString");
    LOAD(fc_pattern_get_integer, fontconfig, "FcPatternGetInteger");
    LOAD(fc_pattern_destroy, fontconfig, "FcPatternDestroy");
    LOAD(hb_blob_create_from_file_or_fail, harfbuzz, "hb_blob_create_from_file_or_fail");
    LOAD(hb_blob_destroy, harfbuzz, "hb_blob_destroy");
    LOAD(hb_face_create, harfbuzz, "hb_face_create");
    LOAD(hb_face_destroy, harfbuzz, "hb_face_destroy");
    LOAD(hb_font_create, harfbuzz, "hb_font_create");
    LOAD(hb_font_destroy, harfbuzz, "hb_font_destroy");
    LOAD(hb_ot_font_set_funcs, harfbuzz, "hb_ot_font_set_funcs");
    LOAD(hb_font_set_scale, harfbuzz, "hb_font_set_scale");
    LOAD(hb_font_get_h_extents, harfbuzz, "hb_font_get_h_extents");
    LOAD(hb_buffer_create, harfbuzz, "hb_buffer_create");
    LOAD(hb_buffer_destroy, harfbuzz, "hb_buffer_destroy");
    LOAD(hb_buffer_add_utf8, harfbuzz, "hb_buffer_add_utf8");
    LOAD(hb_buffer_guess_segment_properties, harfbuzz, "hb_buffer_guess_segment_properties");
    LOAD(hb_shape, harfbuzz, "hb_shape");
    LOAD(hb_buffer_get_glyph_infos, harfbuzz, "hb_buffer_get_glyph_infos");
    LOAD(hb_buffer_get_glyph_positions, harfbuzz, "hb_buffer_get_glyph_positions");
#undef LOAD
    loaded = api.fc_init() ? 1 : -1;
    return loaded > 0;
}

static uint16_t get_u16(const uint8_t *input) { return (uint16_t)input[0] | (uint16_t)input[1] << 8; }
static uint32_t get_u32(const uint8_t *input)
{
    return (uint32_t)input[0] | (uint32_t)input[1] << 8
        | (uint32_t)input[2] << 16 | (uint32_t)input[3] << 24;
}
static void put_u16(uint8_t *output, uint16_t value)
{
    output[0] = (uint8_t)value;
    output[1] = (uint8_t)(value >> 8);
}
static void put_u32(uint8_t *output, uint32_t value)
{
    output[0] = (uint8_t)value;
    output[1] = (uint8_t)(value >> 8);
    output[2] = (uint8_t)(value >> 16);
    output[3] = (uint8_t)(value >> 24);
}

static int64_t shape(const uint8_t *input, size_t input_size,
    uint8_t *output, size_t output_capacity)
{
    if (input_size < 14 || input[0] != 1) return -22;
    const uint16_t family_length = get_u16(input + 1);
    const uint16_t weight = get_u16(input + 3);
    const uint8_t italic = input[5];
    const uint32_t size = get_u32(input + 6);
    const uint32_t text_length = get_u32(input + 10);
    if (family_length < 1 || family_length > 255 || weight < 1 || weight > 1000
        || italic > 1 || size < 65536 || size > 268435456
        || text_length > 65535 || input_size != 14u + family_length + text_length) return -22;
    if (!load_api()) return -38;
    char family[256];
    memcpy(family, input + 14, family_length);
    family[family_length] = '\0';
    if (memchr(family, '\0', family_length)) return -22;
    FcPattern *request = api.fc_pattern_create();
    if (!request) return -12;
    int font_weight = 80 + ((int)weight - 400) * 120 / 300;
    if (font_weight < 0) font_weight = 0;
    if (font_weight > 210) font_weight = 210;
    if (!api.fc_pattern_add_string(request, "family", (const unsigned char *)family)
        || !api.fc_pattern_add_integer(request, "weight", font_weight)
        || !api.fc_pattern_add_integer(request, "slant", italic ? 100 : 0)) {
        api.fc_pattern_destroy(request);
        return -12;
    }
    api.fc_config_substitute(NULL, request, 0);
    api.fc_default_substitute(request);
    int match_result = 0;
    FcPattern *match = api.fc_font_match(NULL, request, &match_result);
    api.fc_pattern_destroy(request);
    if (!match) return -2;
    unsigned char *file = NULL;
    unsigned char *resolved = NULL;
    int face_index = 0;
    if (api.fc_pattern_get_string(match, "file", 0, &file) != 0
        || api.fc_pattern_get_string(match, "family", 0, &resolved) != 0) {
        api.fc_pattern_destroy(match);
        return -2;
    }
    api.fc_pattern_get_integer(match, "index", 0, &face_index);
    const size_t resolved_length = strlen((const char *)resolved);
    const size_t path_length = strlen((const char *)file);
    if (resolved_length > 255 || path_length > 4095) {
        api.fc_pattern_destroy(match);
        return -22;
    }
    char resolved_name[256];
    char font_path[4096];
    memcpy(resolved_name, resolved, resolved_length + 1);
    memcpy(font_path, file, path_length + 1);
    hb_blob_t *blob = api.hb_blob_create_from_file_or_fail(font_path);
    api.fc_pattern_destroy(match);
    if (!blob) return -2;
    hb_face_t *face = api.hb_face_create(blob, (unsigned)face_index);
    api.hb_blob_destroy(blob);
    if (!face) return -2;
    hb_font_t *font = api.hb_font_create(face);
    api.hb_face_destroy(face);
    if (!font) return -12;
    api.hb_ot_font_set_funcs(font);
    api.hb_font_set_scale(font, (int)size, (int)size);
    hb_font_extents_t extents = {0, 0, 0};
    if (!api.hb_font_get_h_extents(font, &extents)) {
        api.hb_font_destroy(font);
        return -5;
    }
    hb_buffer_t *buffer = api.hb_buffer_create();
    if (!buffer) { api.hb_font_destroy(font); return -12; }
    api.hb_buffer_add_utf8(buffer, (const char *)(input + 14 + family_length),
        (int)text_length, 0, (int)text_length);
    api.hb_buffer_guess_segment_properties(buffer);
    api.hb_shape(font, buffer, NULL, 0);
    unsigned count = 0;
    hb_glyph_info_t *glyphs = api.hb_buffer_get_glyph_infos(buffer, &count);
    hb_glyph_position_t *positions = api.hb_buffer_get_glyph_positions(buffer, NULL);
    const size_t required = 19u + resolved_length + (size_t)count * 24u;
    if (required > output_capacity || (count > 0 && (!glyphs || !positions))) {
        api.hb_buffer_destroy(buffer);
        api.hb_font_destroy(font);
        return required > output_capacity ? -28 : -5;
    }
    output[0] = strlen(family) != resolved_length
        || memcmp(family, resolved_name, resolved_length) != 0;
    put_u16(output + 1, (uint16_t)resolved_length);
    memcpy(output + 3, resolved_name, resolved_length);
    put_u32(output + 3 + resolved_length, (uint32_t)extents.ascender);
    put_u32(output + 7 + resolved_length, (uint32_t)extents.descender);
    put_u32(output + 11 + resolved_length, (uint32_t)extents.line_gap);
    put_u32(output + 15 + resolved_length, count);
    size_t cursor = 19u + resolved_length;
    for (unsigned index = 0; index < count; ++index) {
        put_u32(output + cursor, glyphs[index].codepoint);
        put_u32(output + cursor + 4, glyphs[index].cluster);
        put_u32(output + cursor + 8, (uint32_t)positions[index].x_advance);
        put_u32(output + cursor + 12, (uint32_t)positions[index].y_advance);
        put_u32(output + cursor + 16, (uint32_t)positions[index].x_offset);
        put_u32(output + cursor + 20, (uint32_t)positions[index].y_offset);
        cursor += 24;
    }
    api.hb_buffer_destroy(buffer);
    api.hb_font_destroy(font);
    return (int64_t)required;
}

int64_t aila_bytes_v1(const uint8_t *input, size_t input_size,
    uint8_t *output, size_t output_capacity)
{
    if (!input || !output) return -22;
    return shape(input, input_size, output, output_capacity);
}
