#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct CairoSurface CairoSurface;
typedef struct CairoContext CairoContext;
typedef struct PangoLayout PangoLayout;
typedef struct PangoFontDescription PangoFontDescription;

static struct {
    CairoSurface *(*image_surface_create)(int, int, int);
    void (*surface_destroy)(CairoSurface *);
    int (*surface_status)(CairoSurface *);
    int (*surface_write_to_png)(CairoSurface *, const char *);
    CairoContext *(*create)(CairoSurface *);
    void (*destroy)(CairoContext *);
    void (*set_source_rgba)(CairoContext *, double, double, double, double);
    void (*rectangle)(CairoContext *, double, double, double, double);
    void (*fill)(CairoContext *);
    void (*stroke)(CairoContext *);
    void (*move_to)(CairoContext *, double, double);
    void (*save)(CairoContext *);
    void (*restore)(CairoContext *);
    void (*clip)(CairoContext *);
    PangoLayout *(*pango_create_layout)(CairoContext *);
    void (*pango_show_layout)(CairoContext *, PangoLayout *);
    void (*pango_set_text)(PangoLayout *, const char *, int);
    void (*pango_set_font)(PangoLayout *, const PangoFontDescription *);
    PangoFontDescription *(*pango_font_from_string)(const char *);
    void (*pango_font_free)(PangoFontDescription *);
    void (*object_unref)(void *);
} api;

static int loaded;

static int load_render_api(void)
{
    if (loaded) return 1;
    void *cairo = dlopen("libcairo.so.2", RTLD_NOW | RTLD_LOCAL | RTLD_NODELETE);
    void *pango = dlopen("libpangocairo-1.0.so.0", RTLD_NOW | RTLD_LOCAL | RTLD_NODELETE);
    void *gobject = dlopen("libgobject-2.0.so.0", RTLD_NOW | RTLD_LOCAL | RTLD_NODELETE);
    if (!cairo || !pango || !gobject) return 0;
#define LOAD(field, library, symbol) do { \
    api.field = dlsym(library, symbol); \
    if (!api.field) return 0; \
} while (0)
    LOAD(image_surface_create, cairo, "cairo_image_surface_create");
    LOAD(surface_destroy, cairo, "cairo_surface_destroy");
    LOAD(surface_status, cairo, "cairo_surface_status");
    LOAD(surface_write_to_png, cairo, "cairo_surface_write_to_png");
    LOAD(create, cairo, "cairo_create");
    LOAD(destroy, cairo, "cairo_destroy");
    LOAD(set_source_rgba, cairo, "cairo_set_source_rgba");
    LOAD(rectangle, cairo, "cairo_rectangle");
    LOAD(fill, cairo, "cairo_fill");
    LOAD(stroke, cairo, "cairo_stroke");
    LOAD(move_to, cairo, "cairo_move_to");
    LOAD(save, cairo, "cairo_save");
    LOAD(restore, cairo, "cairo_restore");
    LOAD(clip, cairo, "cairo_clip");
    LOAD(pango_create_layout, pango, "pango_cairo_create_layout");
    LOAD(pango_show_layout, pango, "pango_cairo_show_layout");
    LOAD(pango_set_text, pango, "pango_layout_set_text");
    LOAD(pango_set_font, pango, "pango_layout_set_font_description");
    LOAD(pango_font_from_string, pango, "pango_font_description_from_string");
    LOAD(pango_font_free, pango, "pango_font_description_free");
    LOAD(object_unref, gobject, "g_object_unref");
#undef LOAD
    loaded = 1;
    return 1;
}

static int read_u16(const uint8_t **cursor, const uint8_t *end, uint16_t *value)
{
    if (end - *cursor < 2) return 0;
    *value = (uint16_t)((*cursor)[0] | (uint16_t)(*cursor)[1] << 8);
    *cursor += 2;
    return 1;
}

static int read_u32(const uint8_t **cursor, const uint8_t *end, uint32_t *value)
{
    if (end - *cursor < 4) return 0;
    *value = (uint32_t)(*cursor)[0] | (uint32_t)(*cursor)[1] << 8
        | (uint32_t)(*cursor)[2] << 16 | (uint32_t)(*cursor)[3] << 24;
    *cursor += 4;
    return 1;
}

static void set_color(CairoContext *context, uint32_t rgba)
{
    api.set_source_rgba(context, (double)(rgba >> 24) / 255.0,
        (double)((rgba >> 16) & 255) / 255.0,
        (double)((rgba >> 8) & 255) / 255.0, (double)(rgba & 255) / 255.0);
}

static int paint(CairoContext *context, const uint8_t **cursor, const uint8_t *end, uint16_t count)
{
    unsigned depth = 0;
    for (unsigned index = 0; index < count; ++index) {
        if (end - *cursor < 1) return -EINVAL;
        uint8_t kind = *(*cursor)++;
        uint32_t x, y, width, height, rgba;
        uint16_t font, text_length;
        if (!read_u32(cursor, end, &x) || !read_u32(cursor, end, &y)
            || !read_u32(cursor, end, &width) || !read_u32(cursor, end, &height)
            || !read_u32(cursor, end, &rgba) || !read_u16(cursor, end, &font)
            || !read_u16(cursor, end, &text_length) || end - *cursor < text_length) return -EINVAL;
        const char *text = (const char *)*cursor;
        *cursor += text_length;
        if (kind == 1 || kind == 2) {
            set_color(context, rgba);
            api.rectangle(context, (int32_t)x, (int32_t)y, width, height);
            if (kind == 1) api.fill(context); else api.stroke(context);
        } else if (kind == 3) {
            if (!font) return -EINVAL;
            char description[32];
            snprintf(description, sizeof(description), "Sans %u", font);
            PangoFontDescription *style = api.pango_font_from_string(description);
            PangoLayout *layout = api.pango_create_layout(context);
            if (!style || !layout) {
                if (style) api.pango_font_free(style);
                if (layout) api.object_unref(layout);
                return -ENOMEM;
            }
            api.pango_set_font(layout, style);
            api.pango_set_text(layout, text, text_length);
            set_color(context, rgba);
            api.save(context);
            api.rectangle(context, (int32_t)x, (int32_t)y, width, height);
            api.clip(context);
            api.move_to(context, (int32_t)x, (int32_t)y);
            api.pango_show_layout(context, layout);
            api.restore(context);
            api.object_unref(layout);
            api.pango_font_free(style);
        } else if (kind == 4) {
            api.save(context);
            api.rectangle(context, (int32_t)x, (int32_t)y, width, height);
            api.clip(context);
            ++depth;
        } else if (kind == 5) {
            if (!depth) return -EINVAL;
            api.restore(context);
            --depth;
        } else return -EINVAL;
    }
    if (depth || *cursor != end) return -EINVAL;
    return 0;
}

static int64_t render_png(const uint8_t *input, size_t count)
{
    const uint8_t *cursor = input + 1;
    const uint8_t *end = input + count;
    uint32_t width, height;
    uint16_t path_length, commands;
    if (!read_u32(&cursor, end, &width) || !read_u32(&cursor, end, &height)
        || !read_u16(&cursor, end, &path_length) || !width || !height || width > 10000 || height > 10000
        || (uint64_t)width * height > 16777216
        || !path_length || path_length > 4095 || end - cursor < path_length) return -EINVAL;
    if (memchr(cursor, 0, path_length)) return -EINVAL;
    char path[4096];
    memcpy(path, cursor, path_length);
    path[path_length] = 0;
    cursor += path_length;
    if (!read_u16(&cursor, end, &commands)) return -EINVAL;
    if (!load_render_api()) return -ENOSYS;
    CairoSurface *surface = api.image_surface_create(0, (int)width, (int)height);
    if (!surface) return -ENOMEM;
    int result = -ENOMEM;
    if (api.surface_status(surface) == 0) {
        CairoContext *context = api.create(surface);
        if (context) {
            result = paint(context, &cursor, end, commands);
            api.destroy(context);
            if (!result && api.surface_write_to_png(surface, path) != 0) result = -EIO;
        }
    }
    api.surface_destroy(surface);
    return result;
}

int64_t aila_bytes_v1(const uint8_t *input, size_t count, uint8_t *output, size_t capacity)
{
    (void)output;
    (void)capacity;
    if (!input || count < 1) return -EINVAL;
    if (input[0] == 5) return render_png(input, count);
    return -EINVAL;
}
