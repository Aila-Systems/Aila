#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <limits.h>
#include <stdatomic.h>
#include "font-platform.h"
#include <harfbuzz/hb.h>
#include <harfbuzz/hb-ot.h>
#include <fontconfig/fontconfig.h>

static struct {
    int (*fc_init)(void);
    FcPattern *(*fc_pattern_create)(void);
    int (*fc_pattern_add_string)(FcPattern *, const char *, const unsigned char *);
    int (*fc_pattern_add_integer)(FcPattern *, const char *, int);
    int (*fc_pattern_add_charset)(FcPattern *, const char *, const FcCharSet *);
    int (*fc_config_substitute)(void *, FcPattern *, int);
    void (*fc_default_substitute)(FcPattern *);
    FcPattern *(*fc_font_match)(void *, FcPattern *, int *);
    FcFontSet *(*fc_font_sort)(void *, FcPattern *, int, FcCharSet **, int *);
    void (*fc_font_set_destroy)(FcFontSet *);
    int (*fc_pattern_get_string)(const FcPattern *, const char *, int, unsigned char **);
    int (*fc_pattern_get_integer)(const FcPattern *, const char *, int, int *);
    int (*fc_pattern_get_charset)(const FcPattern *, const char *, int, FcCharSet **);
    FcResult (*fc_pattern_get_with_binding)(const FcPattern *, const char *, int, FcValue *, FcValueBinding *);
    int (*fc_str_cmp_ignore_case)(const FcChar8 *, const FcChar8 *);
    void (*fc_pattern_destroy)(FcPattern *);
    FcCharSet *(*fc_charset_create)(void);
    int (*fc_charset_add_char)(FcCharSet *, FcChar32);
    int (*fc_charset_is_subset)(const FcCharSet *, const FcCharSet *);
    void (*fc_charset_destroy)(FcCharSet *);
    hb_blob_t *(*hb_blob_create_from_file_or_fail)(const char *);
    unsigned (*hb_blob_get_length)(hb_blob_t *);
    void (*hb_blob_destroy)(hb_blob_t *);
    hb_face_t *(*hb_face_create)(hb_blob_t *, unsigned);
    hb_face_t *(*hb_face_reference)(hb_face_t *);
    hb_blob_t *(*hb_face_reference_table)(const hb_face_t *, hb_tag_t);
    void (*hb_face_destroy)(hb_face_t *);
    hb_font_t *(*hb_font_create)(hb_face_t *);
    void (*hb_font_destroy)(hb_font_t *);
    hb_face_t *(*hb_font_get_face)(hb_font_t *);
    unsigned (*hb_face_get_glyph_count)(const hb_face_t *);
    void (*hb_ot_font_set_funcs)(hb_font_t *);
    void (*hb_font_set_scale)(hb_font_t *, int, int);
    int (*hb_font_get_h_extents)(hb_font_t *, hb_font_extents_t *);
    hb_bool_t (*hb_ot_metrics_get_position)(hb_font_t *, hb_ot_metrics_tag_t, hb_position_t *);
    hb_bool_t (*hb_font_get_nominal_glyph)(hb_font_t *, hb_codepoint_t, hb_codepoint_t *);
    hb_bool_t (*hb_font_get_glyph_extents)(hb_font_t *, hb_codepoint_t, hb_glyph_extents_t *);
    hb_buffer_t *(*hb_buffer_create)(void);
    void (*hb_buffer_destroy)(hb_buffer_t *);
    void (*hb_buffer_add_utf8)(hb_buffer_t *, const char *, int, unsigned, int);
    void (*hb_buffer_set_direction)(hb_buffer_t *, hb_direction_t);
    void (*hb_buffer_set_script)(hb_buffer_t *, hb_script_t);
    void (*hb_buffer_guess_segment_properties)(hb_buffer_t *);
    void (*hb_shape)(hb_font_t *, hb_buffer_t *, const hb_feature_t *, unsigned);
    hb_glyph_info_t *(*hb_buffer_get_glyph_infos)(hb_buffer_t *, unsigned *);
    hb_glyph_position_t *(*hb_buffer_get_glyph_positions)(hb_buffer_t *, unsigned *);
    hb_draw_funcs_t *(*hb_draw_funcs_create)(void);
    void (*hb_draw_funcs_destroy)(hb_draw_funcs_t *);
    void (*hb_draw_funcs_set_move_to_func)(hb_draw_funcs_t *, hb_draw_move_to_func_t, void *, hb_destroy_func_t);
    void (*hb_draw_funcs_set_line_to_func)(hb_draw_funcs_t *, hb_draw_line_to_func_t, void *, hb_destroy_func_t);
    void (*hb_draw_funcs_set_quadratic_to_func)(hb_draw_funcs_t *, hb_draw_quadratic_to_func_t, void *, hb_destroy_func_t);
    void (*hb_draw_funcs_set_cubic_to_func)(hb_draw_funcs_t *, hb_draw_cubic_to_func_t, void *, hb_destroy_func_t);
    void (*hb_draw_funcs_set_close_path_func)(hb_draw_funcs_t *, hb_draw_close_path_func_t, void *, hb_destroy_func_t);
    void (*hb_font_draw_glyph)(hb_font_t *, hb_codepoint_t, hb_draw_funcs_t *, void *);
} api;

static int loaded;
static int draw_loaded;
static void *harfbuzz_handle;
static atomic_flag api_init_lock = ATOMIC_FLAG_INIT;
static atomic_flag draw_init_lock = ATOMIC_FLAG_INIT;

static void lock_flag(atomic_flag *flag)
{
    while (atomic_flag_test_and_set_explicit(flag, memory_order_acquire)) { }
}

static void unlock_flag(atomic_flag *flag)
{
    atomic_flag_clear_explicit(flag, memory_order_release);
}

// Reopening the same font file for every eight glyph outlines dominates
// repeated frames. Keep a few immutable faces; each caller gets its own font
// object and scale. The file identity check invalidates a replaced font.
enum { FACE_CACHE_LIMIT = 4 };
static struct {
    char path[FONT_PATH_LIMIT];
    uint32_t index;
    FontFileIdentity identity;
    hb_face_t *face;
    uint64_t used;
} face_cache[FACE_CACHE_LIMIT];
static atomic_flag face_cache_lock = ATOMIC_FLAG_INIT;
static uint64_t face_cache_clock;

static void lock_faces(void)
{
    lock_flag(&face_cache_lock);
}

static void unlock_faces(void)
{
    unlock_flag(&face_cache_lock);
}

static int same_file(unsigned slot, const char *path, uint32_t index,
    const FontFileIdentity *identity)
{
    const FontFileIdentity *stored = &face_cache[slot].identity;
    return face_cache[slot].face && face_cache[slot].index == index
        && stored->device == identity->device && stored->file == identity->file
        && stored->size == identity->size && stored->modified == identity->modified
        && stored->changed == identity->changed
        && stored->modified_nanoseconds == identity->modified_nanoseconds
        && stored->changed_nanoseconds == identity->changed_nanoseconds
        && strcmp(face_cache[slot].path, path) == 0;
}

static hb_face_t *find_face(const char *path, uint32_t index,
    const FontFileIdentity *identity)
{
    hb_face_t *face = NULL;
    lock_faces();
    for (unsigned slot = 0; slot < FACE_CACHE_LIMIT; ++slot) {
        if (same_file(slot, path, index, identity)) {
            face = api.hb_face_reference(face_cache[slot].face);
            face_cache[slot].used = ++face_cache_clock;
            break;
        }
    }
    unlock_faces();
    return face;
}

static hb_face_t *remember_face(const char *path, uint32_t index,
    const FontFileIdentity *identity, hb_face_t *opened)
{
    lock_faces();
    unsigned oldest = 0;
    for (unsigned slot = 0; slot < FACE_CACHE_LIMIT; ++slot) {
        if (same_file(slot, path, index, identity)) {
            hb_face_t *shared = api.hb_face_reference(face_cache[slot].face);
            face_cache[slot].used = ++face_cache_clock;
            unlock_faces();
            api.hb_face_destroy(opened);
            return shared;
        }
        if (!face_cache[slot].face || face_cache[slot].used < face_cache[oldest].used) {
            oldest = slot;
        }
    }
    if (face_cache[oldest].face) api.hb_face_destroy(face_cache[oldest].face);
    strcpy(face_cache[oldest].path, path);
    face_cache[oldest].index = index;
    face_cache[oldest].identity = *identity;
    face_cache[oldest].face = api.hb_face_reference(opened);
    face_cache[oldest].used = ++face_cache_clock;
    unlock_faces();
    return opened;
}

static int load_api(void)
{
    lock_flag(&api_init_lock);
    if (loaded) {
        const int ready = loaded > 0;
        unlock_flag(&api_init_lock);
        return ready;
    }
    void *fontconfig = open_fontconfig();
    void *harfbuzz = open_harfbuzz();
    if (!fontconfig || !harfbuzz) {
        loaded = -1;
        unlock_flag(&api_init_lock);
        return 0;
    }
    harfbuzz_handle = harfbuzz;
#define LOAD(field, library, symbol) do { \
    api.field = font_library_symbol(library, symbol); \
    if (!api.field) { loaded = -1; unlock_flag(&api_init_lock); return 0; } \
} while (0)
    LOAD(fc_init, fontconfig, "FcInit");
    LOAD(fc_pattern_create, fontconfig, "FcPatternCreate");
    LOAD(fc_pattern_add_string, fontconfig, "FcPatternAddString");
    LOAD(fc_pattern_add_integer, fontconfig, "FcPatternAddInteger");
    LOAD(fc_pattern_add_charset, fontconfig, "FcPatternAddCharSet");
    LOAD(fc_config_substitute, fontconfig, "FcConfigSubstitute");
    LOAD(fc_default_substitute, fontconfig, "FcDefaultSubstitute");
    LOAD(fc_font_match, fontconfig, "FcFontMatch");
    LOAD(fc_font_sort, fontconfig, "FcFontSort");
    LOAD(fc_font_set_destroy, fontconfig, "FcFontSetDestroy");
    LOAD(fc_pattern_get_string, fontconfig, "FcPatternGetString");
    LOAD(fc_pattern_get_integer, fontconfig, "FcPatternGetInteger");
    LOAD(fc_pattern_get_charset, fontconfig, "FcPatternGetCharSet");
    LOAD(fc_str_cmp_ignore_case, fontconfig, "FcStrCmpIgnoreCase");
    api.fc_pattern_get_with_binding = font_library_symbol(fontconfig, "FcPatternGetWithBinding");
    LOAD(fc_pattern_destroy, fontconfig, "FcPatternDestroy");
    LOAD(fc_charset_create, fontconfig, "FcCharSetCreate");
    LOAD(fc_charset_add_char, fontconfig, "FcCharSetAddChar");
    LOAD(fc_charset_is_subset, fontconfig, "FcCharSetIsSubset");
    LOAD(fc_charset_destroy, fontconfig, "FcCharSetDestroy");
    LOAD(hb_blob_create_from_file_or_fail, harfbuzz, "hb_blob_create_from_file_or_fail");
    LOAD(hb_blob_get_length, harfbuzz, "hb_blob_get_length");
    LOAD(hb_blob_destroy, harfbuzz, "hb_blob_destroy");
    LOAD(hb_face_create, harfbuzz, "hb_face_create");
    LOAD(hb_face_reference, harfbuzz, "hb_face_reference");
    LOAD(hb_face_reference_table, harfbuzz, "hb_face_reference_table");
    LOAD(hb_face_destroy, harfbuzz, "hb_face_destroy");
    LOAD(hb_font_create, harfbuzz, "hb_font_create");
    LOAD(hb_font_destroy, harfbuzz, "hb_font_destroy");
    LOAD(hb_font_get_face, harfbuzz, "hb_font_get_face");
    LOAD(hb_ot_font_set_funcs, harfbuzz, "hb_ot_font_set_funcs");
    LOAD(hb_font_set_scale, harfbuzz, "hb_font_set_scale");
    LOAD(hb_font_get_h_extents, harfbuzz, "hb_font_get_h_extents");
    api.hb_ot_metrics_get_position = font_library_symbol(harfbuzz, "hb_ot_metrics_get_position");
    api.hb_font_get_nominal_glyph = font_library_symbol(harfbuzz, "hb_font_get_nominal_glyph");
    api.hb_font_get_glyph_extents = font_library_symbol(harfbuzz, "hb_font_get_glyph_extents");
    LOAD(hb_buffer_create, harfbuzz, "hb_buffer_create");
    LOAD(hb_buffer_destroy, harfbuzz, "hb_buffer_destroy");
    LOAD(hb_buffer_add_utf8, harfbuzz, "hb_buffer_add_utf8");
    LOAD(hb_buffer_set_direction, harfbuzz, "hb_buffer_set_direction");
    LOAD(hb_buffer_set_script, harfbuzz, "hb_buffer_set_script");
    LOAD(hb_buffer_guess_segment_properties, harfbuzz, "hb_buffer_guess_segment_properties");
    LOAD(hb_shape, harfbuzz, "hb_shape");
    LOAD(hb_buffer_get_glyph_infos, harfbuzz, "hb_buffer_get_glyph_infos");
    LOAD(hb_buffer_get_glyph_positions, harfbuzz, "hb_buffer_get_glyph_positions");
#undef LOAD
    loaded = api.fc_init() ? 1 : -1;
    const int ready = loaded > 0;
    unlock_flag(&api_init_lock);
    return ready;
}

static int load_draw_api(void)
{
    lock_flag(&draw_init_lock);
    if (draw_loaded) {
        const int ready = draw_loaded > 0;
        unlock_flag(&draw_init_lock);
        return ready;
    }
    if (!load_api()) {
        unlock_flag(&draw_init_lock);
        return 0;
    }
#define LOAD_DRAW(field, symbol) do { \
    api.field = font_library_symbol(harfbuzz_handle, symbol); \
    if (!api.field) { draw_loaded = -1; unlock_flag(&draw_init_lock); return 0; } \
} while (0)
    LOAD_DRAW(hb_draw_funcs_create, "hb_draw_funcs_create");
    LOAD_DRAW(hb_draw_funcs_destroy, "hb_draw_funcs_destroy");
    LOAD_DRAW(hb_draw_funcs_set_move_to_func, "hb_draw_funcs_set_move_to_func");
    LOAD_DRAW(hb_draw_funcs_set_line_to_func, "hb_draw_funcs_set_line_to_func");
    LOAD_DRAW(hb_draw_funcs_set_quadratic_to_func, "hb_draw_funcs_set_quadratic_to_func");
    LOAD_DRAW(hb_draw_funcs_set_cubic_to_func, "hb_draw_funcs_set_cubic_to_func");
    LOAD_DRAW(hb_draw_funcs_set_close_path_func, "hb_draw_funcs_set_close_path_func");
    LOAD_DRAW(hb_face_get_glyph_count, "hb_face_get_glyph_count");
    LOAD_DRAW(hb_font_draw_glyph, "hb_font_draw_glyph");
#undef LOAD_DRAW
    draw_loaded = 1;
    unlock_flag(&draw_init_lock);
    return 1;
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

static int open_font_file(const char *path, uint32_t face_index,
    uint32_t size, hb_font_t **opened)
{
    if (strlen(path) >= sizeof face_cache[0].path) return -22;
    FontFileIdentity identity;
    if (!read_font_identity(path, &identity)) return -2;
    hb_face_t *face = find_face(path, face_index, &identity);
    if (!face) {
        hb_blob_t *blob = api.hb_blob_create_from_file_or_fail(path);
        if (!blob) return -2;
        face = api.hb_face_create(blob, face_index);
        api.hb_blob_destroy(blob);
        if (face) face = remember_face(path, face_index, &identity, face);
    }
    if (!face) return -2;
    hb_font_t *font = api.hb_font_create(face);
    api.hb_face_destroy(face);
    if (!font) return -12;
    api.hb_ot_font_set_funcs(font);
    api.hb_font_set_scale(font, (int)size, (int)size);
    *opened = font;
    return 0;
}

static FcPattern *font_request(const char *family, uint16_t weight,
    uint8_t italic, const FcCharSet *coverage)
{
    FcPattern *request = api.fc_pattern_create();
    if (!request) return NULL;
    int font_weight = FC_WEIGHT_REGULAR
        + ((int)weight - 400) * (FC_WEIGHT_BOLD - FC_WEIGHT_REGULAR) / 300;
    if (font_weight < FC_WEIGHT_THIN) font_weight = FC_WEIGHT_THIN;
    if (font_weight > FC_WEIGHT_BLACK) font_weight = FC_WEIGHT_BLACK;
    if (!api.fc_pattern_add_string(request, FC_FAMILY, (const unsigned char *)family)
        || !api.fc_pattern_add_integer(request, FC_WEIGHT, font_weight)
        || !api.fc_pattern_add_integer(request, FC_SLANT,
            italic ? FC_SLANT_ITALIC : FC_SLANT_ROMAN)
        || (coverage && !api.fc_pattern_add_charset(request, FC_CHARSET, coverage))) {
        api.fc_pattern_destroy(request);
        return NULL;
    }
    api.fc_config_substitute(NULL, request, FcMatchPattern);
    api.fc_default_substitute(request);
    return request;
}

static int open_matched_font(FcPattern *match, uint32_t size,
    hb_font_t **opened, char resolved_name[256],
    char *resolved_path, uint32_t *resolved_index)
{
    unsigned char *file = NULL;
    unsigned char *resolved = NULL;
    int face_index = 0;
    if (api.fc_pattern_get_string(match, FC_FILE, 0, &file) != FcResultMatch
        || api.fc_pattern_get_string(match, FC_FAMILY, 0, &resolved) != FcResultMatch)
        return -2;
    api.fc_pattern_get_integer(match, FC_INDEX, 0, &face_index);
    const size_t resolved_length = strlen((const char *)resolved);
    const size_t path_length = strlen((const char *)file);
    if (resolved_length > 255 || path_length < 1 || path_length > 4095
        || face_index < 0) return -22;
    char font_path[FONT_PATH_LIMIT];
    memcpy(resolved_name, resolved, resolved_length + 1);
    memcpy(font_path, file, path_length + 1);
    if (resolved_path) memcpy(resolved_path, file, path_length + 1);
    if (resolved_index) *resolved_index = (uint32_t)face_index;
    return open_font_file(font_path, (uint32_t)face_index, size, opened);
}

static int has_family(const FcPattern *font, const FcChar8 *requested)
{
    FcChar8 *actual;
    for (int index = 0;
        api.fc_pattern_get_string(font, FC_FAMILY, index, &actual) == FcResultMatch; ++index) {
        if (api.fc_str_cmp_ignore_case(actual, requested) == 0) return 1;
    }
    return 0;
}

static int is_named_match(const FcPattern *request, const FcPattern *font, const FcChar8 *family)
{
    if (has_family(font, family)) return 1;
    if (!api.fc_pattern_get_with_binding) return 0;
    // Strong names include configured aliases. Weak names are last-resort
    // matches for families the application can skip in its own list.
    FcValue value;
    FcValueBinding binding;
    for (int index = 0;
        api.fc_pattern_get_with_binding(request, FC_FAMILY, index, &value, &binding) == FcResultMatch; ++index) {
        if (binding == FcValueBindingStrong && value.type == FcTypeString && has_family(font, value.u.s)) return 1;
    }
    return 0;
}

static int open_font(const uint8_t *family_bytes, uint16_t family_length,
    uint16_t weight, uint8_t italic, uint32_t size,
    hb_font_t **opened, char resolved_name[256],
    char *resolved_path, uint32_t *resolved_index, int named)
{
    if (family_length < 1 || family_length > 255 || weight < 1 || weight > 1000
        || italic > 1 || size == 0 || size > 268435456) return -22;
    if (!load_api()) return -38;
    char family[256];
    memcpy(family, family_bytes, family_length);
    family[family_length] = '\0';
    if (memchr(family, '\0', family_length)) return -22;
    FcPattern *request = font_request(family, weight, italic, NULL);
    if (!request) return -12;
    int match_result = 0;
    FcPattern *match = api.fc_font_match(NULL, request, &match_result);
    const int accepted = match && (!named || is_named_match(request, match, (const FcChar8 *)family));
    api.fc_pattern_destroy(request);
    if (!match) return -2;
    const int result = accepted
        ? open_matched_font(match, size, opened, resolved_name, resolved_path, resolved_index) : -2;
    api.fc_pattern_destroy(match);
    return result;
}

static int build_coverage(const uint8_t *text, uint32_t length, FcCharSet **result)
{
    FcCharSet *coverage = api.fc_charset_create();
    if (!coverage) return -12;
    uint32_t offset = 0;
    while (offset < length) {
        const uint8_t first = text[offset++];
        uint32_t scalar = first;
        uint32_t following = 0;
        if (first >= 0xc2 && first <= 0xdf) {
            scalar = first & 0x1f;
            following = 1;
        } else if (first >= 0xe0 && first <= 0xef) {
            scalar = first & 0x0f;
            following = 2;
        } else if (first >= 0xf0 && first <= 0xf4) {
            scalar = first & 0x07;
            following = 3;
        } else if (first >= 0x80) {
            api.fc_charset_destroy(coverage);
            return -22;
        }
        if (following > length - offset) {
            api.fc_charset_destroy(coverage);
            return -22;
        }
        for (uint32_t index = 0; index < following; ++index) {
            const uint8_t next = text[offset++];
            if ((next & 0xc0) != 0x80) {
                api.fc_charset_destroy(coverage);
                return -22;
            }
            scalar = (scalar << 6) | (next & 0x3f);
        }
        if ((following == 1 && scalar < 0x80)
            || (following == 2 && scalar < 0x800)
            || (following == 3 && scalar < 0x10000)
            || (scalar >= 0xd800 && scalar <= 0xdfff)
            || scalar > 0x10ffff) {
            api.fc_charset_destroy(coverage);
            return -22;
        }
        if (!api.fc_charset_add_char(coverage, scalar)) {
            api.fc_charset_destroy(coverage);
            return -12;
        }
    }
    *result = coverage;
    return 0;
}

// Prefer one face covering the entire line when the requested face contains
// .notdef. A later multi-run path can split a line when no such face exists.
static int open_covering_font(const uint8_t *family_bytes, uint16_t family_length,
    uint16_t weight, uint8_t italic, uint32_t size,
    const uint8_t *text, uint32_t text_length, hb_font_t **opened,
    char resolved_name[256], char resolved_path[FONT_PATH_LIMIT], uint32_t *resolved_index)
{
    FcCharSet *coverage = NULL;
    const int built = build_coverage(text, text_length, &coverage);
    if (built) return built;
    char family[256];
    memcpy(family, family_bytes, family_length);
    family[family_length] = '\0';
    FcPattern *request = font_request(family, weight, italic, coverage);
    if (!request) { api.fc_charset_destroy(coverage); return -12; }
    int sort_result = 0;
    FcFontSet *candidates = api.fc_font_sort(NULL, request, 0, NULL, &sort_result);
    api.fc_pattern_destroy(request);
    int result = -2;
    if (candidates) {
        for (int index = 0; index < candidates->nfont; ++index) {
            FcCharSet *available = NULL;
            FcPattern *candidate = candidates->fonts[index];
            if (api.fc_pattern_get_charset(candidate, FC_CHARSET, 0,
                &available) != FcResultMatch
                || !api.fc_charset_is_subset(coverage, available)) continue;
            result = open_matched_font(candidate, size, opened,
                resolved_name, resolved_path, resolved_index);
            if (result == 0) break;
        }
        api.fc_font_set_destroy(candidates);
    }
    api.fc_charset_destroy(coverage);
    return result;
}

typedef struct {
    const uint8_t *text;
    uint32_t length;
    uint32_t first;
    uint32_t count;
    hb_direction_t direction;
    hb_script_t script;
    int disable_optional_ligatures;
} ShapeItem;

static int shape_font(hb_font_t *font, const ShapeItem *item,
    hb_buffer_t **shaped, hb_glyph_info_t **glyphs,
    hb_glyph_position_t **positions, unsigned *count, int allow_missing)
{
    hb_buffer_t *buffer = api.hb_buffer_create();
    if (!buffer) return -12;
    api.hb_buffer_add_utf8(buffer, (const char *)item->text,
        (int)item->length, item->first, (int)item->count);
    if (item->direction != HB_DIRECTION_INVALID) api.hb_buffer_set_direction(buffer, item->direction);
    if (item->script != HB_SCRIPT_INVALID) api.hb_buffer_set_script(buffer, item->script);
    api.hb_buffer_guess_segment_properties(buffer);
    static const hb_feature_t disable_ligatures[] = {
        { HB_TAG('l', 'i', 'g', 'a'), 0, HB_FEATURE_GLOBAL_START, HB_FEATURE_GLOBAL_END },
        { HB_TAG('c', 'l', 'i', 'g'), 0, HB_FEATURE_GLOBAL_START, HB_FEATURE_GLOBAL_END },
        { HB_TAG('d', 'l', 'i', 'g'), 0, HB_FEATURE_GLOBAL_START, HB_FEATURE_GLOBAL_END },
        { HB_TAG('h', 'l', 'i', 'g'), 0, HB_FEATURE_GLOBAL_START, HB_FEATURE_GLOBAL_END }
    };
    if (item->disable_optional_ligatures) {
        api.hb_shape(font, buffer, disable_ligatures, sizeof(disable_ligatures) / sizeof(disable_ligatures[0]));
    } else {
        api.hb_shape(font, buffer, NULL, 0);
    }
    *glyphs = api.hb_buffer_get_glyph_infos(buffer, count);
    *positions = api.hb_buffer_get_glyph_positions(buffer, NULL);
    if (*count > 0 && (!*glyphs || !*positions)) {
        api.hb_buffer_destroy(buffer);
        return -5;
    }
    if (!allow_missing) {
        for (unsigned index = 0; index < *count; ++index) {
            if ((*glyphs)[index].codepoint == 0) {
                api.hb_buffer_destroy(buffer);
                return -2;
            }
        }
    }
    *shaped = buffer;
    return 0;
}

// Select without shaping or requiring metrics from the primary face. The
// response is also the optional suffix accepted by subsequent shape calls.
static int64_t select_primary_face(const uint8_t *input, size_t length,
    uint8_t *output, size_t capacity)
{
    enum { HEADER_SIZE = 10 };
    if (length < HEADER_SIZE) return -22;
    const uint16_t requested = get_u16(input + 1);
    if (length != HEADER_SIZE + (size_t)requested) return -22;
    hb_font_t *font = NULL;
    char name[256];
    char path[FONT_PATH_LIMIT];
    uint32_t index = 0;
    const int named = input[0] == 8;
    const int opened = open_font(input + HEADER_SIZE, requested,
        get_u16(input + 3), input[5], get_u32(input + 6), &font, name, path, &index, named);
    if (named && opened == -2) return 0;
    if (opened) return opened;
    api.hb_font_destroy(font);
    const size_t name_length = strlen(name);
    const size_t path_length = strlen(path);
    const size_t required = 6 + name_length + path_length;
    if (name_length == 0) return -5;
    if (required > capacity) return -28;
    put_u32(output, index);
    put_u16(output + 4, (uint16_t)name_length);
    memcpy(output + 6, name, name_length);
    memcpy(output + 6 + name_length, path, path_length);
    return (int64_t)required;
}

// A wrapping operation can pass its primary match back to the provider.
// Fontconfig is still consulted when that face disappears or lacks coverage.
static int open_primary_face(const uint8_t *input, size_t length, uint32_t size,
    hb_font_t **font, char name[256], char path[FONT_PATH_LIMIT], uint32_t *index)
{
    if (length < 8) return -22;
    const uint32_t face_index = get_u32(input);
    const uint16_t name_length = get_u16(input + 4);
    if (face_index > INT_MAX || name_length < 1 || name_length > 255
        || name_length >= length - 6) return -22;
    const size_t path_length = length - 6 - name_length;
    const uint8_t *face_path = input + 6 + name_length;
    if (path_length >= FONT_PATH_LIMIT || memchr(input + 6, '\0', name_length)
        || memchr(face_path, '\0', path_length)) return -22;
    if (!load_api()) return -38;
    memcpy(name, input + 6, name_length);
    name[name_length] = '\0';
    memcpy(path, face_path, path_length);
    path[path_length] = '\0';
    *index = face_index;
    return open_font_file(path, face_index, size, font);
}

enum { HORIZONTAL_METRICS = 10 };

static hb_position_t font_x_height(hb_font_t *font)
{
    hb_position_t height = 0;
    if (api.hb_ot_metrics_get_position
        && api.hb_ot_metrics_get_position(font, HB_OT_METRICS_TAG_X_HEIGHT, &height)
        && height > 0) return height;
    hb_codepoint_t glyph = 0;
    hb_glyph_extents_t extents = {0};
    if (api.hb_font_get_nominal_glyph && api.hb_font_get_glyph_extents
        && api.hb_font_get_nominal_glyph(font, 'x', &glyph) && glyph != 0
        && api.hb_font_get_glyph_extents(font, glyph, &extents)
        && extents.y_bearing > 0) return extents.y_bearing;
    return 0;
}

// The metrics request returns four signed 16.16 values. Zero x-height means unknown.
static int64_t horizontal_metrics(hb_font_t *font, uint8_t *output, size_t capacity)
{
    if (capacity < 16) return -28;
    hb_font_extents_t extents = {0};
    if (!api.hb_font_get_h_extents(font, &extents)) return -5;
    put_u32(output, (uint32_t)extents.ascender);
    put_u32(output + 4, (uint32_t)extents.descender);
    put_u32(output + 8, (uint32_t)extents.line_gap);
    put_u32(output + 12, (uint32_t)font_x_height(font));
    return 16;
}

static int64_t shape(const uint8_t *input, size_t input_size,
    uint8_t *output, size_t output_capacity)
{
    enum { HEADER_SIZE = 26, PRIMARY_FACE = 8, DISABLE_OPTIONAL_LIGATURES = 16 };
    enum { SUBSTITUTED_FAMILY = 1, UNSAFE_BREAK = 2, COVERAGE_FALLBACK = 4 };
    if (input_size < HEADER_SIZE) return -22;
    const int metrics_only = input[0] == HORIZONTAL_METRICS;
    const int raw_clusters = input[0] == 5;
    const int allow_coverage_fallback = input[0] == 1;
    const uint16_t family_length = get_u16(input + 1);
    const uint16_t weight = get_u16(input + 3);
    const uint8_t italic = input[5] & 1;
    const uint8_t flow = (input[5] >> 1) & 3;
    const int has_primary = input[5] & PRIMARY_FACE;
    const uint32_t size = get_u32(input + 6);
    const uint32_t text_length = get_u32(input + 10);
    const uint32_t first = get_u32(input + 14);
    const uint32_t count_bytes = get_u32(input + 18);
    const uint32_t script = get_u32(input + 22);
    const size_t text_end = HEADER_SIZE + (size_t)family_length + text_length;
    if (family_length < 1 || family_length > 255 || weight < 1 || weight > 1000
        || size == 0 || size > 268435456 || text_length > 65535
        || input[5] > 31 || input_size < text_end || (!has_primary && input_size != text_end)
        || first > text_length || count_bytes > text_length - first) return -22;
    if (metrics_only && (text_length != 0 || flow != 0 || script != 0)) return -22;
    hb_direction_t direction = HB_DIRECTION_INVALID;
    if (flow == 1) direction = HB_DIRECTION_LTR;
    if (flow == 2) direction = HB_DIRECTION_RTL;
    if (flow == 3) direction = HB_DIRECTION_TTB;
    const uint8_t *family = input + HEADER_SIZE;
    if (memchr(family, '\0', family_length)) return -22;
    const ShapeItem item = {
        .text = family + family_length, .length = text_length,
        .first = first, .count = count_bytes, .direction = direction, .script = (hb_script_t)script,
        .disable_optional_ligatures = input[5] & DISABLE_OPTIONAL_LIGATURES
    };
    hb_font_t *font = NULL;
    char resolved_name[256];
    char resolved_path[FONT_PATH_LIMIT];
    uint32_t resolved_index = 0;
    int opened = -2;
    if (has_primary) {
        opened = open_primary_face(input + text_end, input_size - text_end, size,
            &font, resolved_name, resolved_path, &resolved_index);
    }
    const int opened_primary = opened == 0;
    if (opened == -2) {
        opened = open_font(family, family_length, weight, italic, size,
            &font, resolved_name, resolved_path, &resolved_index, 0);
    }
    if (opened) return opened;
    if (metrics_only) {
        const int64_t result = horizontal_metrics(font, output, output_capacity);
        api.hb_font_destroy(font);
        return result;
    }
    hb_buffer_t *buffer = NULL;
    hb_glyph_info_t *glyphs = NULL;
    hb_glyph_position_t *positions = NULL;
    unsigned count = 0;
    int shaped = shape_font(font, &item,
        &buffer, &glyphs, &positions, &count, raw_clusters);
    int used_coverage_fallback = 0;
    if (shaped == -2 && allow_coverage_fallback) {
        api.hb_font_destroy(font);
        font = NULL;
        const int chosen = open_covering_font(family, family_length,
            weight, italic, size, item.text + item.first, item.count, &font,
            resolved_name, resolved_path, &resolved_index);
        if (chosen) return chosen;
        used_coverage_fallback = 1;
        shaped = shape_font(font, &item,
            &buffer, &glyphs, &positions, &count, 0);
    }
    if (shaped) { api.hb_font_destroy(font); return shaped; }
    hb_font_extents_t extents = {0};
    if (!api.hb_font_get_h_extents(font, &extents)) {
        api.hb_buffer_destroy(buffer);
        api.hb_font_destroy(font);
        return -5;
    }
    int32_t synthetic_vertical_advance = 0;
    if (direction == HB_DIRECTION_TTB) {
        hb_blob_t *table = api.hb_face_reference_table(api.hb_font_get_face(font), HB_TAG('v', 'm', 't', 'x'));
        const unsigned length = api.hb_blob_get_length(table);
        api.hb_blob_destroy(table);
        if (length == 0) {
            const int64_t ascent = ((int64_t)extents.ascender + 32768) / 65536;
            const int64_t descent = (32768 - (int64_t)extents.descender) / 65536;
            const int64_t advance = (ascent + descent) * 65536;
            if (advance > 0 && advance <= INT32_MAX) synthetic_vertical_advance = -(int32_t)advance;
        }
    }
    const size_t resolved_length = strlen(resolved_name);
    const size_t path_length = strlen(resolved_path);
    const int reused_primary = opened_primary && !used_coverage_fallback;
    const size_t header_size = reused_primary ? 17u : 25u + resolved_length + path_length;
    const size_t required = header_size + (size_t)count * 24u;
    if (required > output_capacity) {
        api.hb_buffer_destroy(buffer);
        api.hb_font_destroy(font);
        return -28;
    }
    output[0] = 0;
    if (used_coverage_fallback || family_length != resolved_length
        || memcmp(family, resolved_name, resolved_length) != 0) output[0] |= SUBSTITUTED_FAMILY;
    if (used_coverage_fallback) output[0] |= COVERAGE_FALLBACK;
    size_t cursor = 1u;
    if (reused_primary) {
        // The input already names this exact face. Only its metrics and glyphs follow.
        output[0] |= PRIMARY_FACE;
    } else {
        put_u16(output + cursor, (uint16_t)resolved_length);
        cursor += 2;
        memcpy(output + cursor, resolved_name, resolved_length);
        cursor += resolved_length;
        put_u16(output + cursor, (uint16_t)path_length);
        cursor += 2;
        memcpy(output + cursor, resolved_path, path_length);
        cursor += path_length;
        put_u32(output + cursor, resolved_index);
        cursor += 4;
    }
    put_u32(output + cursor, (uint32_t)extents.ascender);
    put_u32(output + cursor + 4, (uint32_t)extents.descender);
    put_u32(output + cursor + 8, (uint32_t)extents.line_gap);
    put_u32(output + cursor + 12, count);
    cursor += 16;
    for (unsigned index = 0; index < count; ++index) {
        if (hb_glyph_info_get_glyph_flags(&glyphs[index]) & HB_GLYPH_FLAG_UNSAFE_TO_BREAK) {
            output[0] |= UNSAFE_BREAK;
        }
        put_u32(output + cursor, glyphs[index].codepoint);
        put_u32(output + cursor + 4, glyphs[index].cluster);
        put_u32(output + cursor + 8, (uint32_t)positions[index].x_advance);
        int32_t y_advance = positions[index].y_advance;
        if (synthetic_vertical_advance && y_advance != 0) y_advance = synthetic_vertical_advance;
        put_u32(output + cursor + 12, (uint32_t)y_advance);
        put_u32(output + cursor + 16, (uint32_t)positions[index].x_offset);
        put_u32(output + cursor + 20, (uint32_t)positions[index].y_offset);
        cursor += 24;
    }
    api.hb_buffer_destroy(buffer);
    api.hb_font_destroy(font);
    return (int64_t)required;
}

// Outline packets contain a command count followed by fixed-size records:
// verb:u8 (move, line, quadratic, cubic, close), then six signed 16.16
// coordinates. Keeping the record size fixed makes the Aila reader simple.
typedef struct {
    uint8_t *output;
    size_t capacity;
    uint32_t count;
    int error;
} OutlineWriter;

static void outline_command(OutlineWriter *writer, uint8_t verb,
    const float *coordinates, unsigned coordinate_count)
{
    if (writer->error) return;
    const size_t cursor = 4u + (size_t)writer->count * 25u;
    if (writer->count >= 8192 || cursor + 25u > writer->capacity) {
        writer->error = -28;
        return;
    }
    writer->output[cursor] = verb;
    for (unsigned index = 0; index < 6; ++index) {
        int32_t value = 0;
        if (index < coordinate_count) {
            const float coordinate = coordinates[index];
            if (coordinate != coordinate
                || coordinate < (float)INT32_MIN || coordinate >= 2147483648.0f) {
                writer->error = -22;
                return;
            }
            value = (int32_t)(coordinate < 0 ? coordinate - 0.5f : coordinate + 0.5f);
        }
        put_u32(writer->output + cursor + 1u + (size_t)index * 4u, (uint32_t)value);
    }
    writer->count += 1;
}

static void move_to(hb_draw_funcs_t *functions, void *data, hb_draw_state_t *state,
    float x, float y, void *user_data)
{
    (void)functions; (void)state; (void)user_data;
    const float coordinates[2] = {x, y};
    outline_command(data, 1, coordinates, 2);
}

static void line_to(hb_draw_funcs_t *functions, void *data, hb_draw_state_t *state,
    float x, float y, void *user_data)
{
    (void)functions; (void)state; (void)user_data;
    const float coordinates[2] = {x, y};
    outline_command(data, 2, coordinates, 2);
}

static void quadratic_to(hb_draw_funcs_t *functions, void *data, hb_draw_state_t *state,
    float control_x, float control_y, float x, float y, void *user_data)
{
    (void)functions; (void)state; (void)user_data;
    const float coordinates[4] = {control_x, control_y, x, y};
    outline_command(data, 3, coordinates, 4);
}

static void cubic_to(hb_draw_funcs_t *functions, void *data, hb_draw_state_t *state,
    float first_x, float first_y, float second_x, float second_y,
    float x, float y, void *user_data)
{
    (void)functions; (void)state; (void)user_data;
    const float coordinates[6] = {first_x, first_y, second_x, second_y, x, y};
    outline_command(data, 4, coordinates, 6);
}

static void close_path(hb_draw_funcs_t *functions, void *data,
    hb_draw_state_t *state, void *user_data)
{
    (void)functions; (void)state; (void)user_data;
    outline_command(data, 5, NULL, 0);
}

static hb_draw_funcs_t *create_draw_funcs(void)
{
    hb_draw_funcs_t *functions = api.hb_draw_funcs_create();
    if (!functions) return NULL;
    api.hb_draw_funcs_set_move_to_func(functions, move_to, NULL, NULL);
    api.hb_draw_funcs_set_line_to_func(functions, line_to, NULL, NULL);
    api.hb_draw_funcs_set_quadratic_to_func(functions, quadratic_to, NULL, NULL);
    api.hb_draw_funcs_set_cubic_to_func(functions, cubic_to, NULL, NULL);
    api.hb_draw_funcs_set_close_path_func(functions, close_path, NULL, NULL);
    return functions;
}

static int64_t write_glyph_outline(hb_font_t *font, hb_draw_funcs_t *functions,
    uint32_t glyph, uint32_t glyph_count, uint8_t *output, size_t output_capacity)
{
    if (glyph >= glyph_count) return -2;
    if (output_capacity < 4) return -28;
    OutlineWriter writer = {output, output_capacity, 0, 0};
    api.hb_font_draw_glyph(font, glyph, functions, &writer);
    if (writer.error) return writer.error;
    put_u32(output, writer.count);
    return 4 + (int64_t)writer.count * 25;
}

static int64_t outline(const uint8_t *input, size_t input_size,
    uint8_t *output, size_t output_capacity)
{
    if (input_size < 18 || input[0] != 2) return -22;
    const uint16_t family_length = get_u16(input + 1);
    if (family_length < 1 || family_length > 255
        || get_u32(input + 10) != 4 || input_size != 18u + family_length
        || output_capacity < 4) return -22;
    if (!load_draw_api()) return -38;
    hb_font_t *font = NULL;
    char resolved_name[256];
    const int opened = open_font(input + 14, family_length, get_u16(input + 3),
        input[5], get_u32(input + 6), &font, resolved_name, NULL, NULL, 0);
    if (opened) return opened;
    const uint32_t glyph = get_u32(input + 14 + family_length);
    hb_face_t *face = api.hb_font_get_face(font);
    if (!face || glyph >= api.hb_face_get_glyph_count(face)) {
        api.hb_font_destroy(font);
        return -2;
    }
    hb_draw_funcs_t *functions = create_draw_funcs();
    if (!functions) { api.hb_font_destroy(font); return -12; }
    const int64_t result = write_glyph_outline(font, functions, glyph,
        api.hb_face_get_glyph_count(face), output, output_capacity);
    api.hb_draw_funcs_destroy(functions);
    api.hb_font_destroy(font);
    return result;
}

// Reuse one opened face and one callback table for up to eight glyphs.
// Each result keeps the single-outline wire format after a u32 count.
static int64_t write_outline_batch(hb_font_t *font, const uint8_t *ids,
    uint32_t count, uint8_t *output, size_t output_capacity)
{
    hb_face_t *face = api.hb_font_get_face(font);
    if (!face) return -2;
    const uint32_t glyph_count = api.hb_face_get_glyph_count(face);
    for (uint32_t index = 0; index < count; ++index) {
        if (get_u32(ids + index * 4) >= glyph_count) return -2;
    }
    hb_draw_funcs_t *functions = create_draw_funcs();
    if (!functions) return -12;
    put_u32(output, count);
    size_t cursor = 4;
    int64_t result = -28;
    for (uint32_t index = 0; index < count; ++index) {
        const uint32_t glyph = get_u32(ids + index * 4);
        const int64_t written = write_glyph_outline(font, functions, glyph,
            glyph_count, output + cursor, output_capacity - cursor);
        if (written < 0) { result = written; break; }
        cursor += (size_t)written;
        result = (int64_t)cursor;
    }
    api.hb_draw_funcs_destroy(functions);
    return result;
}

static int64_t outline_batch(const uint8_t *input, size_t input_size,
    uint8_t *output, size_t output_capacity)
{
    if (input_size < 18 || input[0] != 3 || output_capacity < 4) return -22;
    const uint16_t family_length = get_u16(input + 1);
    const uint32_t glyph_bytes = get_u32(input + 10);
    if (family_length < 1 || family_length > 255
        || glyph_bytes < 4 || glyph_bytes > 32 || glyph_bytes % 4 != 0
        || input_size != 14u + family_length + glyph_bytes) return -22;
    if (!load_draw_api()) return -38;
    hb_font_t *font = NULL;
    char resolved_name[256];
    const int opened = open_font(input + 14, family_length, get_u16(input + 3),
        input[5], get_u32(input + 6), &font, resolved_name, NULL, NULL, 0);
    if (opened) return opened;
    const int64_t result = write_outline_batch(font, input + 14 + family_length,
        glyph_bytes / 4, output, output_capacity);
    api.hb_font_destroy(font);
    return result;
}

// The face reference is the exact Fontconfig file and collection index
// returned by shaping. Drawing does not match the family a second time.
static int64_t outline_batch_face(const uint8_t *input, size_t input_size,
    uint8_t *output, size_t output_capacity)
{
    if (input_size < 18 || input[0] != 4 || output_capacity < 4) return -22;
    const uint16_t path_length = get_u16(input + 1);
    const uint32_t face_index = get_u32(input + 3);
    const uint32_t size = get_u32(input + 7);
    const uint16_t count = get_u16(input + 11);
    if (path_length < 1 || path_length > FONT_PATH_LIMIT - 1 || count < 1 || count > 8
        || input[13] != 0 || size == 0 || size > 268435456
        || face_index > INT_MAX || input_size != 14u + path_length + (size_t)count * 4u
        || memchr(input + 14, '\0', path_length)) return -22;
    if (!load_draw_api()) return -38;
    char path[FONT_PATH_LIMIT];
    memcpy(path, input + 14, path_length);
    path[path_length] = '\0';
    hb_font_t *font = NULL;
    const int opened = open_font_file(path, face_index, size, &font);
    if (opened) return opened;
    const int64_t result = write_outline_batch(font, input + 14 + path_length,
        count, output, output_capacity);
    api.hb_font_destroy(font);
    return result;
}

// A renderer can retain coverage between frames only while the font file
// has the same identity as the file used by the outline cache.
static int64_t face_revision(const uint8_t *input, size_t input_size,
    uint8_t *output, size_t output_capacity)
{
    if (input_size < 2 || input_size > FONT_PATH_LIMIT || memchr(input + 1, '\0', input_size - 1)) return -22;
    char path[FONT_PATH_LIMIT];
    memcpy(path, input + 1, input_size - 1);
    path[input_size - 1] = '\0';
    FontFileIdentity identity;
    if (!read_font_identity(path, &identity)) return -2;
    const uint64_t revision[] = { identity.device, identity.file, identity.size,
        identity.modified, identity.modified_nanoseconds, identity.changed, identity.changed_nanoseconds };
    if (output_capacity < sizeof revision) return -105;
    for (size_t field = 0; field < sizeof revision / sizeof revision[0]; ++field) {
        put_u32(output + field * 8, (uint32_t)revision[field]);
        put_u32(output + field * 8 + 4, (uint32_t)(revision[field] >> 32));
    }
    return sizeof revision;
}

#ifdef _WIN32
__declspec(dllexport)
#endif
int64_t aila_bytes_v1(const uint8_t *input, size_t input_size,
    uint8_t *output, size_t output_capacity)
{
    if (!input || !output) return -22;
    if (input_size < 1) return -22;
    if (input[0] == 1 || input[0] == 5 || input[0] == 9 || input[0] == HORIZONTAL_METRICS) {
        return shape(input, input_size, output, output_capacity);
    }
    if (input[0] == 2) return outline(input, input_size, output, output_capacity);
    if (input[0] == 3) return outline_batch(input, input_size, output, output_capacity);
    if (input[0] == 4) return outline_batch_face(input, input_size, output, output_capacity);
    if (input[0] == 6 || input[0] == 8) return select_primary_face(input, input_size, output, output_capacity);
    if (input[0] == 7) return face_revision(input, input_size, output, output_capacity);
    return -22;
}
