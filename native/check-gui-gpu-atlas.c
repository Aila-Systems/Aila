#define _POSIX_C_SOURCE 200809L
#include "../packages/gui/native/gpu-atlas.h"
#include "../packages/gui/native/window-wire.h"

#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES2/gl2.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static _Noreturn void fail(const char *what)
{
    fprintf(stderr, "%s\n", what);
    exit(1);
}

static void check(int ok, const char *what)
{
    if (!ok) fail(what);
}

static EGLDisplay open_display(const char *device)
{
    if (strcmp(device, "surfaceless") == 0) {
        return eglGetPlatformDisplay(EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, NULL);
    }
    const PFNEGLQUERYDEVICESEXTPROC query =
        (PFNEGLQUERYDEVICESEXTPROC)eglGetProcAddress("eglQueryDevicesEXT");
    const PFNEGLGETPLATFORMDISPLAYEXTPROC platform =
        (PFNEGLGETPLATFORMDISPLAYEXTPROC)eglGetProcAddress("eglGetPlatformDisplayEXT");
    EGLDeviceEXT devices[16];
    EGLint count = 0;
    check(query && platform && query(16, devices, &count), "EGL device enumeration");
    char *end = NULL;
    const long index = strtol(device, &end, 10);
    check(end != device && !*end && index >= 0 && index < count, "EGL device index");
    return platform(EGL_PLATFORM_DEVICE_EXT, devices[index], NULL);
}

static uint8_t *read_file(const char *name, size_t *length)
{
    FILE *file = fopen(name, "rb");
    check(file && fseek(file, 0, SEEK_END) == 0, "open capture");
    const long count = ftell(file);
    if (count < 1 || count > 64L * 1024 * 1024) fail("capture size");
    check(fseek(file, 0, SEEK_SET) == 0, "rewind capture");
    const size_t size = (size_t)count;
    uint8_t *bytes = malloc(size);
    check(bytes && fread(bytes, 1, size, file) == size, "read capture");
    check(fclose(file) == 0, "close capture");
    *length = size;
    return bytes;
}

static uint8_t *packet_rect(uint8_t *cursor, uint32_t kind, uint32_t x, uint32_t y,
    uint32_t width, uint32_t height, uint32_t color)
{
    put_u32_at(&cursor, kind);
    put_u32_at(&cursor, x);
    put_u32_at(&cursor, y);
    put_u32_at(&cursor, width);
    put_u32_at(&cursor, height);
    put_u32_at(&cursor, color);
    return cursor;
}

static void reference_rect(uint8_t *pixels, uint32_t surface_width,
    uint32_t x, uint32_t y, uint32_t width, uint32_t height, uint32_t color, const uint8_t *coverage)
{
    for (uint32_t row = 0; row < height; ++row) {
        for (uint32_t col = 0; col < width; ++col) {
            uint8_t *dst = pixels + ((y + row) * surface_width + x + col) * 4;
            const uint32_t alpha = coverage ? ((color & 255) * coverage[row * width + col] + 8) / 16 : color & 255;
            for (int channel = 0; channel < 3; ++channel) {
                const uint32_t src = (color >> (24 - channel * 8)) & 255;
                dst[channel] = (src * alpha + dst[channel] * (255 - alpha) + 127) / 255;
            }
            dst[3] = 255;
        }
    }
}

static size_t test_packet(uint8_t *packet, uint8_t *reference, uint32_t width, uint32_t height)
{
    const uint32_t paper = 0xe9eff5ff, blue = 0x3169adff, ink = 0xc04928cf;
    const uint8_t shape[] = {0, 3, 10, 16, 16, 0, 11, 0, 7, 16, 4, 13};
    memset(reference, 0, (size_t)width * height * 4);
    uint8_t *cursor = packet;
    put_u32_at(&cursor, width);
    put_u32_at(&cursor, height);
    cursor = packet_rect(cursor, 1, 0, 0, width, height, paper);
    cursor = packet_rect(cursor, 1, 3, 5, 6, 7, blue);
    cursor = packet_rect(cursor, 2, 5, 6, 4, 3, ink);
    memcpy(cursor, shape, sizeof shape); cursor += sizeof shape;
    cursor = packet_rect(cursor, 2, 11, 14, 4, 3, ink);
    memcpy(cursor, shape, sizeof shape); cursor += sizeof shape;
    reference_rect(reference, width, 0, 0, width, height, paper, NULL);
    reference_rect(reference, width, 3, 5, 6, 7, blue, NULL);
    reference_rect(reference, width, 5, 6, 4, 3, ink, shape);
    reference_rect(reference, width, 11, 14, 4, 3, ink, shape);
    return (size_t)(cursor - packet);
}

static void check_pixels(uint8_t *readback, const uint8_t *reference, uint32_t width, uint32_t height)
{
    glReadPixels(0, 0, width, height, GL_RGBA, GL_UNSIGNED_BYTE, readback);
    check(glGetError() == GL_NO_ERROR, "read pixels");
    int maximum = 0;
    size_t different = 0;
    for (uint32_t row = 0; row < height; ++row) {
        const uint8_t *actual_row = readback + (size_t)(height - row - 1) * width * 4;
        const uint8_t *expected_row = reference + (size_t)row * width * 4;
        for (size_t offset = 0; offset < (size_t)width * 4; offset += 4) {
            int pixel_delta = 0;
            for (size_t i = 0; i < 4; ++i) {
                const int delta = abs(actual_row[offset + i] - expected_row[offset + i]);
                if (delta > pixel_delta) pixel_delta = delta;
            }
            if (pixel_delta) ++different;
            if (pixel_delta > maximum) maximum = pixel_delta;
        }
    }
    printf("pixels=%ux%u changed=%zu max_channel_delta=%d\n", width, height, different, maximum);
    check(maximum <= 1, "readback differs from software by more than one channel unit");
}

static uint64_t now_ns(void)
{
    struct timespec time;
    check(clock_gettime(CLOCK_MONOTONIC, &time) == 0, "monotonic clock");
    return (uint64_t)time.tv_sec * 1000000000 + time.tv_nsec;
}

static int compare_u64(const void *left, const void *right)
{
    const uint64_t a = *(const uint64_t *)left, b = *(const uint64_t *)right;
    return (a > b) - (a < b);
}

int main(int argc, char **argv)
{
    check(argc == 2 || argc == 4, "usage: check-gui-gpu-atlas surfaceless|DEVICE_INDEX [scene.bin reference.rgba]");
    GuiGpuAtlas *atlas = NULL;
    check(gui_gpu_atlas_create(&atlas) == -ENOTSUP && !atlas, "creation without a context");
    const EGLDisplay display = open_display(argv[1]);
    EGLint major = 0, minor = 0;
    check(display != EGL_NO_DISPLAY && eglInitialize(display, &major, &minor), "initialize EGL");
    check(eglBindAPI(EGL_OPENGL_ES_API), "bind GLES");
    const EGLint format[] = {EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
        EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT, EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8,
        EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8, EGL_NONE};
    EGLConfig config;
    EGLint configs = 0;
    check(eglChooseConfig(display, format, &config, 1, &configs) && configs, "choose RGBA8 format");

    uint8_t fixture[256], software[32 * 24 * 4];
    uint32_t width = 32, height = 24;
    size_t length = test_packet(fixture, software, width, height);
    const uint8_t *packet = fixture, *reference = software;
    uint8_t *input = NULL, *expected = NULL;
    if (argc == 4) {
        size_t expected_size;
        input = read_file(argv[2], &length);
        expected = read_file(argv[3], &expected_size);
        check(length >= 8, "capture header");
        width = get_u32(input); height = get_u32(input + 4);
        check(width && height && width <= 10000 && height <= 10000
            && expected_size == (uint64_t)width * height * 4, "software capture dimensions");
        packet = input; reference = expected;
    }
    const EGLint pbuffer[] = {EGL_WIDTH, (EGLint)width, EGL_HEIGHT, (EGLint)height, EGL_NONE};
    const EGLint context_args[] = {EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE};
    EGLSurface surface = eglCreatePbufferSurface(display, config, pbuffer);
    EGLContext context = eglCreateContext(display, config, EGL_NO_CONTEXT, context_args);
    check(surface != EGL_NO_SURFACE && context != EGL_NO_CONTEXT
        && eglMakeCurrent(display, surface, surface, context), "make GLES context current");
    printf("EGL=%d.%d renderer=%s API=%s\n", major, minor,
        (const char *)glGetString(GL_RENDERER), (const char *)glGetString(GL_VERSION));
    const size_t size = (size_t)width * height * 4;
    uint8_t *rendered = malloc(size);
    check(rendered != NULL, "readback allocation");

    check(gui_gpu_atlas_create(&atlas) == 0, "create GPU atlas");
    GuiGpuAtlasStats first, next;
    check(gui_gpu_atlas_draw(atlas, packet, length, width, height, &first) == 0, "render cold frame");
    check_pixels(rendered, reference, width, height);
    check(first.texture_upload_bytes > 0 && first.masks > 0, "expected atlas upload");
    if (argc == 2) check(first.commands == 4 && first.masks == 1, "identical masks share one atlas entry");
    check(gui_gpu_atlas_draw(atlas, packet, length, width, height, &next) == 0
        && next.texture_upload_bytes == 0 && next.texture_bytes == first.texture_bytes, "reuse uploaded rows");

    check(gui_gpu_atlas_draw(atlas, packet, length - 1, width, height, NULL) == -EINVAL,
        "reject truncated frame");
    check(gui_gpu_atlas_draw(atlas, packet, length, width + 1, height, NULL) == -EINVAL,
        "reject wrong framebuffer dimensions");
    check_pixels(rendered, reference, width, height);

    if (argc == 2) {
        uint8_t *rectangle_x = fixture + 8 + 24 + 4;
        put_u32(rectangle_x, width);
        check(gui_gpu_atlas_draw(atlas, fixture, length, width, height, NULL) == -EINVAL,
            "reject a command outside the framebuffer");
        put_u32(rectangle_x, 3);
        fixture[length - 1] = 17;
        check(gui_gpu_atlas_draw(atlas, fixture, length, width, height, NULL) == -EINVAL,
            "reject invalid coverage without drawing");
        check_pixels(rendered, reference, width, height);
        const size_t second_command_size = 24 + 4 * 3;
        fixture[length - second_command_size - 1] = 0;
        fixture[length - 1] = 0;
        check(gui_gpu_atlas_draw(atlas, fixture, length, width, height, &next) == 0
            && next.masks == 1 && next.texture_upload_bytes > 0
            && next.texture_upload_bytes < first.texture_upload_bytes, "upload only a changed coverage row");
        check(gui_gpu_atlas_draw(atlas, fixture, length, width, height, &next) == 0
            && next.texture_upload_bytes == 0, "retain a changed upload");
        reference_rect(software, width, 8, 8, 1, 1, 0x3169adff, NULL);
        reference_rect(software, width, 14, 16, 1, 1, 0xe9eff5ff, NULL);
        check_pixels(rendered, reference, width, height);
        test_packet(fixture, software, width, height);
        fixture[8 + 20] = 254;
        check(gui_gpu_atlas_draw(atlas, fixture, length, width, height, NULL) == -ENOTSUP,
            "transparent background selects the software path");
        fixture[8 + 20] = 255;
        check(gui_gpu_atlas_draw(atlas, fixture, length, width, height, &next) == 0
            && next.texture_upload_bytes > 0, "restore a previous mask");

        const uint8_t column[] = {0, 0, 0, 16};
        uint8_t *extra = packet_rect(fixture + length, 2, 22, 12, 1, 4, 0xc04928cf);
        memcpy(extra, column, sizeof column);
        const size_t grown = (size_t)(extra - fixture) + sizeof column;
        check(gui_gpu_atlas_draw(atlas, fixture, grown, width, height, &next) == 0
            && next.texture_bytes == first.texture_bytes && next.texture_upload_bytes > 0
            && next.texture_upload_bytes < first.texture_upload_bytes, "initialize newly used texture rows");
        reference_rect(software, width, 22, 12, 1, 4, 0xc04928cf, column);
        check_pixels(rendered, reference, width, height);
        test_packet(fixture, software, width, height);
    }

    enum { SAMPLES = 24 };
    uint64_t prep[SAMPLES], upload[SAMPLES], submit[SAMPLES], complete[SAMPLES];
    for (int i = 0; i < SAMPLES; ++i) {
        const uint64_t start = now_ns();
        check(gui_gpu_atlas_draw(atlas, packet, length, width, height, &next) == 0
            && next.texture_upload_bytes == 0, "repeated frame");
        glFinish();
        complete[i] = now_ns() - start;
        prep[i] = next.prepare_ns;
        upload[i] = next.upload_ns;
        submit[i] = next.submit_ns;
    }
    qsort(prep, SAMPLES, sizeof(*prep), compare_u64);
    qsort(upload, SAMPLES, sizeof(*upload), compare_u64);
    qsort(submit, SAMPLES, sizeof(*submit), compare_u64);
    qsort(complete, SAMPLES, sizeof(*complete), compare_u64);
    printf("commands=%zu masks=%zu texture=%zu cold_upload=%zu warm_upload=%zu vertex_bytes=%zu "
        "prepare_p50_ms=%.3f upload_p50_ms=%.3f submit_p50_ms=%.3f total_p50_ms=%.3f total_p95_ms=%.3f\n",
        next.commands, next.masks, next.texture_bytes, first.texture_upload_bytes, next.texture_upload_bytes,
        next.vertex_bytes, prep[SAMPLES / 2] / 1e6, upload[SAMPLES / 2] / 1e6, submit[SAMPLES / 2] / 1e6,
        complete[SAMPLES / 2] / 1e6, complete[SAMPLES - 2] / 1e6);

    check(eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT)
        && eglDestroyContext(display, context), "release the context");
    check(gui_gpu_atlas_draw(atlas, packet, length, width, height, NULL) == -ENOTSUP,
        "unavailable context selects software");
    gui_gpu_atlas_destroy(atlas, 0);
    context = eglCreateContext(display, config, EGL_NO_CONTEXT, context_args);
    check(context != EGL_NO_CONTEXT && eglMakeCurrent(display, surface, surface, context), "recreate GLES context");
    check(gui_gpu_atlas_create(&atlas) == 0
        && gui_gpu_atlas_draw(atlas, packet, length, width, height, &next) == 0
        && next.texture_upload_bytes > 0, "rebuild atlas after context loss");
    check_pixels(rendered, reference, width, height);
    gui_gpu_atlas_destroy(atlas, 1);
    check(eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT)
        && eglDestroyContext(display, context) && eglDestroySurface(display, surface)
        && eglTerminate(display), "release EGL");
    free(rendered);
    free(input);
    free(expected);
    return 0;
}
