#define _POSIX_C_SOURCE 200809L
#include "gpu-atlas.h"
#include "window-wire.h"

#include <GLES2/gl2.h>
#include <errno.h>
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
    GLuint program, texture, vertex_buffer;
    GLint atlas_y_scale;
    Vertex *vertices;
    size_t vertex_capacity;
    uint8_t *staging, *uploaded;
    uint32_t allocated_rows, uploaded_rows;
    Mask masks[MASK_INDEX_SIZE];
    uint32_t next_x, next_y, row_height, masks_used;
};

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

static uint64_t monotonic_ns(void)
{
    struct timespec time;
    if (clock_gettime(CLOCK_MONOTONIC, &time) != 0) return 0;
    return (uint64_t)time.tv_sec * 1000000000 + time.tv_nsec;
}

static GLuint compile_shader(GLenum kind, const char *source)
{
    const GLuint shader = glCreateShader(kind);
    if (!shader) return 0;
    glShaderSource(shader, 1, &source, NULL);
    glCompileShader(shader);
    GLint ok = 0;
    glGetShaderiv(shader, GL_COMPILE_STATUS, &ok);
    if (ok) return shader;
    glDeleteShader(shader);
    return 0;
}

static GLuint make_program(void)
{
    const GLuint vertex = compile_shader(GL_VERTEX_SHADER, vertex_shader);
    const GLuint fragment = compile_shader(GL_FRAGMENT_SHADER, fragment_shader);
    GLuint program = 0;
    if (vertex && fragment) {
        program = glCreateProgram();
        if (program) {
            glAttachShader(program, vertex);
            glAttachShader(program, fragment);
            glBindAttribLocation(program, 0, "position");
            glBindAttribLocation(program, 1, "atlasUV");
            glBindAttribLocation(program, 2, "color");
            glLinkProgram(program);
            GLint ok = 0;
            glGetProgramiv(program, GL_LINK_STATUS, &ok);
            if (!ok) {
                glDeleteProgram(program);
                program = 0;
            }
        }
    }
    if (vertex) glDeleteShader(vertex);
    if (fragment) glDeleteShader(fragment);
    return program;
}

void gui_gpu_atlas_destroy(GuiGpuAtlas *atlas, int context_current)
{
    if (!atlas) return;
    if (context_current) {
        if (atlas->vertex_buffer) glDeleteBuffers(1, &atlas->vertex_buffer);
        if (atlas->texture) glDeleteTextures(1, &atlas->texture);
        if (atlas->program) glDeleteProgram(atlas->program);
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
    const char *version = (const char *)glGetString(GL_VERSION);
    if (!version || strncmp(version, "OpenGL ES ", sizeof("OpenGL ES ") - 1) != 0) return -ENOTSUP;
    GLint edge = 0, range[2] = {0, 0}, precision = 0;
    glGetIntegerv(GL_MAX_TEXTURE_SIZE, &edge);
    glGetShaderPrecisionFormat(GL_FRAGMENT_SHADER, GL_HIGH_FLOAT, range, &precision);
    if (edge < ATLAS_EDGE || precision < 16 || glGetError() != GL_NO_ERROR) return -ENOTSUP;

    GuiGpuAtlas *atlas = calloc(1, sizeof(*atlas));
    if (!atlas) return -ENOMEM;
    atlas->staging = calloc(ATLAS_EDGE, ATLAS_EDGE);
    atlas->uploaded = malloc((size_t)ATLAS_EDGE * ATLAS_EDGE);
    if (!atlas->staging || !atlas->uploaded) {
        gui_gpu_atlas_destroy(atlas, 0);
        return -ENOMEM;
    }
    atlas->program = make_program();
    if (!atlas->program) {
        gui_gpu_atlas_destroy(atlas, 1);
        return -ENOTSUP;
    }
    atlas->atlas_y_scale = glGetUniformLocation(atlas->program, "atlasYScale");
    const GLint coverage = glGetUniformLocation(atlas->program, "coverage");
    glGenTextures(1, &atlas->texture);
    glGenBuffers(1, &atlas->vertex_buffer);
    if (atlas->atlas_y_scale < 0 || coverage < 0 || !atlas->texture || !atlas->vertex_buffer) {
        gui_gpu_atlas_destroy(atlas, 1);
        return -EIO;
    }
    glUseProgram(atlas->program);
    glUniform1i(coverage, 0);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D, atlas->texture);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    if (glGetError() != GL_NO_ERROR) {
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
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D, atlas->texture);
    glPixelStorei(GL_UNPACK_ALIGNMENT, 1);
    if (rows > atlas->allocated_rows) {
        uint32_t capacity = atlas->allocated_rows ? atlas->allocated_rows : 1;
        while (capacity < rows) capacity *= 2;
        glTexImage2D(GL_TEXTURE_2D, 0, GL_ALPHA, ATLAS_EDGE, capacity, 0,
            GL_ALPHA, GL_UNSIGNED_BYTE, NULL);
        atlas->allocated_rows = capacity;
        atlas->uploaded_rows = 0;
    }
    glUniform1f(atlas->atlas_y_scale, (float)ATLAS_EDGE / atlas->allocated_rows);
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
        glTexSubImage2D(GL_TEXTURE_2D, 0, 0, first, ATLAS_EDGE, row - first,
            GL_ALPHA, GL_UNSIGNED_BYTE, atlas->staging + offset);
        memcpy(atlas->uploaded + offset, atlas->staging + offset, bytes);
        stats->texture_upload_bytes += bytes;
    }
    if (rows > atlas->uploaded_rows) atlas->uploaded_rows = rows;
    stats->texture_bytes = (size_t)atlas->allocated_rows * ATLAS_EDGE;
}

int gui_gpu_atlas_draw(GuiGpuAtlas *atlas, const uint8_t *packet, size_t length,
    uint32_t width, uint32_t height, GuiGpuAtlasStats *stats)
{
    if (!atlas || !glGetString(GL_VERSION)) return -ENOTSUP;
    GuiGpuAtlasStats measured = {0};
    const uint64_t prepared_at = monotonic_ns();
    const int error = prepare(atlas, packet, length, width, height, &measured.commands);
    if (error) return error;
    const uint64_t upload_at = monotonic_ns();
    measured.prepare_ns = upload_at - prepared_at;
    measured.masks = atlas->masks_used;
    glUseProgram(atlas->program);
    upload_texture(atlas, &measured);
    const size_t vertices = measured.commands * VERTICES_PER_RECT;
    measured.vertex_bytes = vertices * sizeof(Vertex);
    glBindBuffer(GL_ARRAY_BUFFER, atlas->vertex_buffer);
    glBufferData(GL_ARRAY_BUFFER, measured.vertex_bytes, atlas->vertices, GL_STREAM_DRAW);
    if (glGetError() != GL_NO_ERROR) {
        atlas->allocated_rows = 0;
        atlas->uploaded_rows = 0;
        return -EIO;
    }
    const uint64_t draw_at = monotonic_ns();
    measured.upload_ns = draw_at - upload_at;
    glViewport(0, 0, width, height);
    glDisable(GL_DITHER);
    glDisable(GL_SCISSOR_TEST);
    glDisable(GL_DEPTH_TEST);
    glDisable(GL_STENCIL_TEST);
    glDisable(GL_CULL_FACE);
    glColorMask(GL_TRUE, GL_TRUE, GL_TRUE, GL_TRUE);
    glEnable(GL_BLEND);
    glBlendEquation(GL_FUNC_ADD);
    glBlendFuncSeparate(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA, GL_ONE, GL_ONE_MINUS_SRC_ALPHA);
    glEnableVertexAttribArray(0);
    glEnableVertexAttribArray(1);
    glEnableVertexAttribArray(2);
    glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, sizeof(Vertex), (void *)offsetof(Vertex, x));
    glVertexAttribPointer(1, 2, GL_FLOAT, GL_FALSE, sizeof(Vertex), (void *)offsetof(Vertex, u));
    glVertexAttribPointer(2, 4, GL_FLOAT, GL_FALSE, sizeof(Vertex), (void *)offsetof(Vertex, r));
    glDrawArrays(GL_TRIANGLES, 0, (GLsizei)vertices);
    if (glGetError() != GL_NO_ERROR) return -EIO;
    measured.submit_ns = monotonic_ns() - draw_at;
    if (stats) *stats = measured;
    return 0;
}
