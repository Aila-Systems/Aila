#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#include "gpu-atlas.h"
#include "window-wire.h"

#include "gpu-gles.h"
#include <dlfcn.h>
#include <pthread.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

enum {
    ATLAS_EDGE = 1024, MASK_INDEX_SIZE = 4096,
    MAX_COMMANDS = 65536, MAX_PACKET = 16 * 1024 * 1024,
    MAX_FRAME_EDGE = 10000, MAX_FRAME_PIXELS = 16777216,
    FRAME_HEADER = 8, COMMAND_HEADER = 24,
    SOLID_RECT = 1, COVERAGE_RECT = 2,
    COVERAGE_MAX = 16, VERTICES_PER_RECT = 6
};

typedef struct {
    GLfloat x, y, u, v, r, g, b, a;
} Vertex;

typedef struct {
    uint32_t kind, x, y, width, height, color;
    const uint8_t *coverage;
} Draw;

typedef struct {
    const uint8_t *coverage;
    uint32_t width, height, x, y;
} Mask;

struct GuiGpuAtlas {
    GLuint program, texture, vertex_buffer, vertex_array;
    GLenum mask_format;
    GLint mask_storage;
    GLint atlas_y_scale;
    Vertex *vertices;
    size_t vertex_capacity;
    uint8_t *staging, *uploaded;
    uint32_t allocated_rows, uploaded_rows;
    Mask masks[MASK_INDEX_SIZE];
    uint32_t next_x, next_y, row_height, masks_used;
};

static struct {
#define DECLARE_GLES(type, name, args) type (*name) args;
    GUI_GLES_SYMBOLS(DECLARE_GLES)
    GUI_GLES_PRECISION_SYMBOL(DECLARE_GLES)
    GUI_GL_VERTEX_ARRAY_SYMBOLS(DECLARE_GLES)
#undef DECLARE_GLES
} gl;
static pthread_once_t load_gles_once = PTHREAD_ONCE_INIT;
static int gles_available;

static void load_gles(void)
{
    void *embedded = dlopen("libGLESv2.so.2", RTLD_NOW | RTLD_LOCAL);
    void *desktop = dlopen("libGL.so.1", RTLD_NOW | RTLD_LOCAL);
    if (!embedded && !desktop) return;
#define LOAD_GLES(type, name, args) \
    gl.name = embedded ? dlsym(embedded, "gl" #name) : NULL; \
    if (!gl.name && desktop) gl.name = dlsym(desktop, "gl" #name); \
    if (!gl.name) goto unavailable;
    GUI_GLES_SYMBOLS(LOAD_GLES)
#undef LOAD_GLES
    gl.GetShaderPrecisionFormat = embedded ? dlsym(embedded, "glGetShaderPrecisionFormat") : NULL;
#define LOAD_VERTEX_ARRAY(type, name, args) \
    gl.name = desktop ? dlsym(desktop, "gl" #name) : NULL;
    GUI_GL_VERTEX_ARRAY_SYMBOLS(LOAD_VERTEX_ARRAY)
#undef LOAD_VERTEX_ARRAY
    gles_available = 1;
    return;

unavailable:
    if (embedded) dlclose(embedded);
    if (desktop) dlclose(desktop);
}

static const char vertex_shader[] =
    "attribute vec2 position; attribute vec2 atlasUV; attribute vec4 color;"
    "varying highp vec2 uv; varying highp vec4 rgba;"
    "void main() { gl_Position = vec4(position, 0., 1.); uv = atlasUV; rgba = color; }";

static const char fragment_shader[] =
    "precision highp float; varying highp vec2 uv; varying highp vec4 rgba;"
    "uniform sampler2D coverage; uniform float atlasYScale;"
    "void main() { float mask = floor(texture2D(coverage, vec2(uv.x, uv.y * atlasYScale)).a * 255. + 0.5);"
    "float alpha = floor((floor(rgba.a * 255. + 0.5) * mask + 8.) / 16.) / 255.;"
    "gl_FragColor = vec4(rgba.rgb, alpha); }";

static const char desktop_vertex_shader[] =
    "#version 150\n"
    "in vec2 position; in vec2 atlasUV; in vec4 color; out vec2 uv; out vec4 rgba;"
    "void main() { gl_Position = vec4(position, 0., 1.); uv = atlasUV; rgba = color; }";

static const char desktop_fragment_shader[] =
    "#version 150\n"
    "in vec2 uv; in vec4 rgba; out vec4 result;"
    "uniform sampler2D coverage; uniform float atlasYScale;"
    "void main() { float mask = floor(texture(coverage, vec2(uv.x, uv.y * atlasYScale)).r * 255. + 0.5);"
    "float alpha = floor((floor(rgba.a * 255. + 0.5) * mask + 8.) / 16.) / 255.;"
    "result = vec4(rgba.rgb, alpha); }";

static uint64_t monotonic_ns(void)
{
    struct timespec time;
    if (clock_gettime(CLOCK_MONOTONIC, &time) != 0) return 0;
    return (uint64_t)time.tv_sec * 1000000000 + time.tv_nsec;
}

static GLuint compile_shader(GLenum kind, const char *source)
{
    const GLuint shader = gl.CreateShader(kind);
    if (!shader) return 0;
    gl.ShaderSource(shader, 1, &source, NULL);
    gl.CompileShader(shader);
    GLint ok = 0;
    gl.GetShaderiv(shader, GL_COMPILE_STATUS, &ok);
    if (ok) return shader;
    gl.DeleteShader(shader);
    return 0;
}

static GLuint make_program(int embedded)
{
    const GLuint vertex = compile_shader(GL_VERTEX_SHADER, embedded ? vertex_shader : desktop_vertex_shader);
    const GLuint fragment = compile_shader(GL_FRAGMENT_SHADER, embedded ? fragment_shader : desktop_fragment_shader);
    GLuint program = 0;
    if (vertex && fragment) {
        program = gl.CreateProgram();
        if (program) {
            gl.AttachShader(program, vertex);
            gl.AttachShader(program, fragment);
            gl.BindAttribLocation(program, 0, "position");
            gl.BindAttribLocation(program, 1, "atlasUV");
            gl.BindAttribLocation(program, 2, "color");
            gl.LinkProgram(program);
            GLint ok = 0;
            gl.GetProgramiv(program, GL_LINK_STATUS, &ok);
            if (!ok) {
                gl.DeleteProgram(program);
                program = 0;
            }
        }
    }
    if (vertex) gl.DeleteShader(vertex);
    if (fragment) gl.DeleteShader(fragment);
    return program;
}

void gui_gpu_atlas_destroy(GuiGpuAtlas *atlas, int context_current)
{
    if (!atlas) return;
    if (context_current) {
        if (atlas->vertex_array) gl.DeleteVertexArrays(1, &atlas->vertex_array);
        if (atlas->vertex_buffer) gl.DeleteBuffers(1, &atlas->vertex_buffer);
        if (atlas->texture) gl.DeleteTextures(1, &atlas->texture);
        if (atlas->program) gl.DeleteProgram(atlas->program);
    }
    free(atlas->staging);
    free(atlas->uploaded);
    free(atlas->vertices);
    free(atlas);
}

int gui_gpu_atlas_create(GuiGpuAtlas **out)
{
    if (!out) return -EINVAL;
    *out = NULL;
    pthread_once(&load_gles_once, load_gles);
    if (!gles_available) return -ENOTSUP;
    const char *version = (const char *)gl.GetString(GL_VERSION);
    if (!version) return -ENOTSUP;
    const int embedded = strncmp(version, "OpenGL ES ", sizeof("OpenGL ES ") - 1) == 0;
    if (embedded) {
        if (!gl.GetShaderPrecisionFormat) return -ENOTSUP;
        GLint range[2] = {0, 0}, precision = 0;
        gl.GetShaderPrecisionFormat(GL_FRAGMENT_SHADER, GL_HIGH_FLOAT, range, &precision);
        if (precision < 16) return -ENOTSUP;
    } else {
        int major = 0, minor = 0;
        if (sscanf(version, "%d.%d", &major, &minor) != 2 || major < 3 || (major == 3 && minor < 2)
            || !gl.GenVertexArrays || !gl.DeleteVertexArrays || !gl.BindVertexArray) return -ENOTSUP;
    }
    GLint edge = 0;
    gl.GetIntegerv(GL_MAX_TEXTURE_SIZE, &edge);
    if (edge < ATLAS_EDGE || gl.GetError() != GL_NO_ERROR) return -ENOTSUP;

    GuiGpuAtlas *atlas = calloc(1, sizeof(*atlas));
    if (!atlas) return -ENOMEM;
    atlas->staging = calloc(ATLAS_EDGE, ATLAS_EDGE);
    atlas->uploaded = malloc((size_t)ATLAS_EDGE * ATLAS_EDGE);
    if (!atlas->staging || !atlas->uploaded) {
        gui_gpu_atlas_destroy(atlas, 0);
        return -ENOMEM;
    }
    atlas->mask_format = embedded ? GL_ALPHA : GL_RED;
    atlas->mask_storage = embedded ? GL_ALPHA : GL_R8;
    atlas->program = make_program(embedded);
    if (!atlas->program) {
        gui_gpu_atlas_destroy(atlas, 1);
        return -ENOTSUP;
    }
    atlas->atlas_y_scale = gl.GetUniformLocation(atlas->program, "atlasYScale");
    const GLint coverage = gl.GetUniformLocation(atlas->program, "coverage");
    gl.GenTextures(1, &atlas->texture);
    gl.GenBuffers(1, &atlas->vertex_buffer);
    if (!embedded) gl.GenVertexArrays(1, &atlas->vertex_array);
    if (atlas->atlas_y_scale < 0 || coverage < 0 || !atlas->texture || !atlas->vertex_buffer
        || (!embedded && !atlas->vertex_array)) {
        gui_gpu_atlas_destroy(atlas, 1);
        return -EIO;
    }
    gl.UseProgram(atlas->program);
    gl.Uniform1i(coverage, 0);
    gl.ActiveTexture(GL_TEXTURE0);
    gl.BindTexture(GL_TEXTURE_2D, atlas->texture);
    gl.TexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    gl.TexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    gl.TexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    gl.TexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    if (gl.GetError() != GL_NO_ERROR) {
        gui_gpu_atlas_destroy(atlas, 1);
        return -EIO;
    }
    *out = atlas;
    return 0;
}

static int read_draw(const uint8_t **cursor, const uint8_t *end, uint32_t width, uint32_t height, Draw *draw)
{
    const uint8_t *bytes = *cursor;
    if ((size_t)(end - bytes) < COMMAND_HEADER) return -EINVAL;
    *draw = (Draw){
        .kind = get_u32(bytes), .x = get_u32(bytes + 4), .y = get_u32(bytes + 8),
        .width = get_u32(bytes + 12), .height = get_u32(bytes + 16), .color = get_u32(bytes + 20)
    };
    if (!draw->width || !draw->height || draw->x >= width || draw->y >= height
        || draw->width > width - draw->x || draw->height > height - draw->y) return -EINVAL;
    bytes += COMMAND_HEADER;
    if (draw->kind == COVERAGE_RECT) {
        const size_t size = (size_t)draw->width * draw->height;
        if ((size_t)(end - bytes) < size) return -EINVAL;
        if (draw->width > ATLAS_EDGE || draw->height > ATLAS_EDGE) return -ENOTSUP;
        draw->coverage = bytes;
        bytes += size;
    } else if (draw->kind != SOLID_RECT) {
        return -EINVAL;
    }
    *cursor = bytes;
    return 0;
}

static int find_mask(GuiGpuAtlas *atlas, const Draw *draw, Mask *result)
{
    const size_t size = (size_t)draw->width * draw->height;
    const uint32_t fnv_prime = 16777619u;
    uint32_t hash = (draw->width * fnv_prime) ^ draw->height;
    for (size_t i = 0; i < size; ++i) {
        if (draw->coverage[i] > COVERAGE_MAX) return -EINVAL;
        hash = (hash ^ draw->coverage[i]) * fnv_prime;
    }
    uint32_t slot = hash % MASK_INDEX_SIZE;
    while (atlas->masks[slot].coverage) {
        const Mask *old = &atlas->masks[slot];
        if (old->width == draw->width && old->height == draw->height
            && memcmp(old->coverage, draw->coverage, size) == 0) {
            *result = *old;
            return 0;
        }
        slot = (slot + 1) % MASK_INDEX_SIZE;
        if (slot == hash % MASK_INDEX_SIZE) return -ENOSPC;
    }
    if (draw->width > ATLAS_EDGE - atlas->next_x) {
        atlas->next_x = 0;
        atlas->next_y += atlas->row_height;
        atlas->row_height = 0;
    }
    if (draw->height > ATLAS_EDGE - atlas->next_y) return -ENOSPC;
    const Mask mask = {draw->coverage, draw->width, draw->height, atlas->next_x, atlas->next_y};
    for (uint32_t row = 0; row < draw->height; ++row)
        memcpy(atlas->staging + (mask.y + row) * ATLAS_EDGE + mask.x,
            draw->coverage + (size_t)row * draw->width, draw->width);
    atlas->next_x += draw->width;
    if (draw->height > atlas->row_height) atlas->row_height = draw->height;
    atlas->masks[slot] = mask;
    ++atlas->masks_used;
    *result = mask;
    return 0;
}

static void append_vertices(Vertex *vertices, const Draw *draw, const Mask *mask, uint32_t width, uint32_t height)
{
    float u0 = .5f / ATLAS_EDGE, v0 = u0, u1 = u0, v1 = u0;
    if (draw->coverage) {
        u0 = (float)mask->x / ATLAS_EDGE;
        v0 = (float)mask->y / ATLAS_EDGE;
        u1 = (float)(mask->x + mask->width) / ATLAS_EDGE;
        v1 = (float)(mask->y + mask->height) / ATLAS_EDGE;
    }
    const float left = 2.f * draw->x / width - 1.f;
    const float right = 2.f * (draw->x + draw->width) / width - 1.f;
    const float top = 1.f - 2.f * draw->y / height;
    const float bottom = 1.f - 2.f * (draw->y + draw->height) / height;
    const float r = (draw->color >> 24) / 255.f;
    const float g = ((draw->color >> 16) & 255) / 255.f;
    const float b = ((draw->color >> 8) & 255) / 255.f;
    const float a = (draw->color & 255) / 255.f;
    const Vertex tl = { left, top, u0, v0, r, g, b, a };
    const Vertex tr = { right, top, u1, v0, r, g, b, a };
    const Vertex br = { right, bottom, u1, v1, r, g, b, a };
    const Vertex bl = { left, bottom, u0, v1, r, g, b, a };
    vertices[0] = tl; vertices[1] = tr; vertices[2] = br;
    vertices[3] = tl; vertices[4] = br; vertices[5] = bl;
}

static int prepare(GuiGpuAtlas *atlas, const uint8_t *packet, size_t length,
    uint32_t width, uint32_t height, size_t *commands)
{
    if (!packet || length < FRAME_HEADER + COMMAND_HEADER || !width || !height
        || width > MAX_FRAME_EDGE || height > MAX_FRAME_EDGE
        || (uint64_t)width * height > MAX_FRAME_PIXELS) return -EINVAL;
    if (length > MAX_PACKET) return -ENOSPC;
    if (get_u32(packet) != width || get_u32(packet + 4) != height) return -EINVAL;
    const uint8_t *cursor = packet + FRAME_HEADER, *end = packet + length;
    size_t count = 0;
    while (cursor < end) {
        Draw draw;
        const int error = read_draw(&cursor, end, width, height, &draw);
        if (error) return error;
        if (!count && (draw.kind != SOLID_RECT || draw.x || draw.y
            || draw.width != width || draw.height != height || (draw.color & 255) != 255)) {
            return -ENOTSUP;
        }
        if (++count > MAX_COMMANDS) return -ENOSPC;
    }
    if (count > atlas->vertex_capacity) {
        size_t capacity = atlas->vertex_capacity ? atlas->vertex_capacity : 64;
        while (capacity < count) capacity *= 2;
        Vertex *vertices = realloc(atlas->vertices, capacity * VERTICES_PER_RECT * sizeof(Vertex));
        if (!vertices) return -ENOMEM;
        atlas->vertices = vertices;
        atlas->vertex_capacity = capacity;
    }
    memset(atlas->masks, 0, sizeof(atlas->masks));
    atlas->next_x = 1; atlas->next_y = 0; atlas->row_height = 1; atlas->masks_used = 0;
    atlas->staging[0] = COVERAGE_MAX;
    cursor = packet + FRAME_HEADER;
    for (size_t i = 0; i < count; ++i) {
        Draw draw;
        const int error = read_draw(&cursor, end, width, height, &draw);
        if (error) return error;
        Mask mask = {0};
        if (draw.coverage) {
            const int error = find_mask(atlas, &draw, &mask);
            if (error) return error;
        }
        append_vertices(atlas->vertices + i * VERTICES_PER_RECT, &draw, &mask, width, height);
    }
    *commands = count;
    return 0;
}

static void upload_texture(GuiGpuAtlas *atlas, GuiGpuAtlasStats *stats)
{
    const uint32_t rows = atlas->next_y + atlas->row_height;
    gl.ActiveTexture(GL_TEXTURE0);
    gl.BindTexture(GL_TEXTURE_2D, atlas->texture);
    gl.PixelStorei(GL_UNPACK_ALIGNMENT, 1);
    if (rows > atlas->allocated_rows) {
        uint32_t capacity = atlas->allocated_rows ? atlas->allocated_rows : 1;
        while (capacity < rows) capacity *= 2;
        gl.TexImage2D(GL_TEXTURE_2D, 0, atlas->mask_storage, ATLAS_EDGE, capacity, 0,
            atlas->mask_format, GL_UNSIGNED_BYTE, NULL);
        atlas->allocated_rows = capacity;
        atlas->uploaded_rows = 0;
    }
    gl.Uniform1f(atlas->atlas_y_scale, (float)ATLAS_EDGE / atlas->allocated_rows);
    uint32_t row = 0;
    while (row < rows) {
        const size_t offset = (size_t)row * ATLAS_EDGE;
        if (row < atlas->uploaded_rows
            && memcmp(atlas->staging + offset, atlas->uploaded + offset, ATLAS_EDGE) == 0) {
            ++row;
            continue;
        }
        const uint32_t first = row++;
        while (row < rows && (row >= atlas->uploaded_rows
            || memcmp(atlas->staging + (size_t)row * ATLAS_EDGE,
                atlas->uploaded + (size_t)row * ATLAS_EDGE, ATLAS_EDGE) != 0)) ++row;
        const size_t bytes = (size_t)(row - first) * ATLAS_EDGE;
        gl.TexSubImage2D(GL_TEXTURE_2D, 0, 0, first, ATLAS_EDGE, row - first,
            atlas->mask_format, GL_UNSIGNED_BYTE, atlas->staging + offset);
        memcpy(atlas->uploaded + offset, atlas->staging + offset, bytes);
        stats->texture_upload_bytes += bytes;
    }
    if (rows > atlas->uploaded_rows) atlas->uploaded_rows = rows;
    stats->texture_bytes = (size_t)atlas->allocated_rows * ATLAS_EDGE;
}

int gui_gpu_atlas_draw(GuiGpuAtlas *atlas, const uint8_t *packet, size_t length,
    uint32_t width, uint32_t height, GuiGpuAtlasStats *stats)
{
    if (!atlas || !gl.GetString(GL_VERSION)) return -ENOTSUP;
    GuiGpuAtlasStats measured = {0};
    const uint64_t prepared_at = monotonic_ns();
    const int error = prepare(atlas, packet, length, width, height, &measured.commands);
    if (error) return error;
    const uint64_t upload_at = monotonic_ns();
    measured.prepare_ns = upload_at - prepared_at;
    measured.masks = atlas->masks_used;
    gl.UseProgram(atlas->program);
    upload_texture(atlas, &measured);
    const size_t vertices = measured.commands * VERTICES_PER_RECT;
    measured.vertex_bytes = vertices * sizeof(Vertex);
    measured.vertex_capacity_bytes = atlas->vertex_capacity * VERTICES_PER_RECT * sizeof(Vertex);
    gl.BindBuffer(GL_ARRAY_BUFFER, atlas->vertex_buffer);
    gl.BufferData(GL_ARRAY_BUFFER, measured.vertex_bytes, atlas->vertices, GL_STREAM_DRAW);
    if (gl.GetError() != GL_NO_ERROR) {
        atlas->allocated_rows = 0;
        atlas->uploaded_rows = 0;
        return -EIO;
    }
    const uint64_t draw_at = monotonic_ns();
    measured.upload_ns = draw_at - upload_at;
    gl.Viewport(0, 0, width, height);
    gl.Disable(GL_DITHER);
    gl.Disable(GL_SCISSOR_TEST);
    gl.Disable(GL_DEPTH_TEST);
    gl.Disable(GL_STENCIL_TEST);
    gl.Disable(GL_CULL_FACE);
    gl.ColorMask(GL_TRUE, GL_TRUE, GL_TRUE, GL_TRUE);
    gl.Enable(GL_BLEND);
    gl.BlendEquation(GL_FUNC_ADD);
    gl.BlendFuncSeparate(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA, GL_ONE, GL_ONE_MINUS_SRC_ALPHA);
    if (atlas->vertex_array) gl.BindVertexArray(atlas->vertex_array);
    gl.EnableVertexAttribArray(0);
    gl.EnableVertexAttribArray(1);
    gl.EnableVertexAttribArray(2);
    gl.VertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, sizeof(Vertex), (void *)offsetof(Vertex, x));
    gl.VertexAttribPointer(1, 2, GL_FLOAT, GL_FALSE, sizeof(Vertex), (void *)offsetof(Vertex, u));
    gl.VertexAttribPointer(2, 4, GL_FLOAT, GL_FALSE, sizeof(Vertex), (void *)offsetof(Vertex, r));
    gl.DrawArrays(GL_TRIANGLES, 0, (GLsizei)vertices);
    if (gl.GetError() != GL_NO_ERROR) return -EIO;
    measured.submit_ns = monotonic_ns() - draw_at;
    if (stats) *stats = measured;
    return 0;
}
