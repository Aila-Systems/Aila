#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct GtkWidget GtkWidget;
typedef struct GdkWindow GdkWindow;
typedef struct GdkPixbuf GdkPixbuf;

enum { WINDOW_OPEN = 1, WINDOW_PRESENT = 2, WINDOW_PUMP = 3,
    WINDOW_CAPTURE = 4, WINDOW_CLOSE = 5 };

static struct {
    int (*init_check)(int *, char ***);
    GtkWidget *(*window_new)(int);
    void (*window_set_default_size)(GtkWidget *, int, int);
    void (*window_set_title)(GtkWidget *, const char *);
    void (*window_set_decorated)(GtkWidget *, int);
    GtkWidget *(*image_new)(void);
    void (*image_set_from_pixbuf)(GtkWidget *, GdkPixbuf *);
    void (*container_add)(GtkWidget *, GtkWidget *);
    void (*widget_show_all)(GtkWidget *);
    void (*widget_destroy)(GtkWidget *);
    GdkWindow *(*widget_get_window)(GtkWidget *);
    void (*widget_queue_draw)(GtkWidget *);
    int (*widget_get_scale_factor)(GtkWidget *);
    int (*main_iteration_do)(int);
    void (*window_process_updates)(GdkWindow *, int);
    int (*utf8_validate)(const char *, long, const char **);
    void *(*object_ref_sink)(void *);
    void (*object_unref)(void *);
    GdkPixbuf *(*pixbuf_new_from_data)(const unsigned char *, int, int, int,
        int, int, int, void (*)(unsigned char *, void *), void *);
    GdkPixbuf *(*pixbuf_get_from_window)(GdkWindow *, int, int, int, int);
    unsigned char *(*pixbuf_get_pixels)(GdkPixbuf *);
    int (*pixbuf_get_rowstride)(GdkPixbuf *);
    int (*pixbuf_get_n_channels)(GdkPixbuf *);
    int (*pixbuf_get_width)(GdkPixbuf *);
    int (*pixbuf_get_height)(GdkPixbuf *);
} api;

static int loaded;
static int initialized;
static pthread_t owner_thread;
static struct {
    GtkWidget *window;
    GtkWidget *image;
    uint32_t width, height, id;
} session;
static uint32_t next_window_id;

static int load_api(void)
{
    if (loaded) return loaded > 0;
    void *gtk = dlopen("libgtk-3.so.0", RTLD_NOW | RTLD_LOCAL);
    void *gdk = dlopen("libgdk-3.so.0", RTLD_NOW | RTLD_LOCAL);
    void *pixbuf = dlopen("libgdk_pixbuf-2.0.so.0", RTLD_NOW | RTLD_LOCAL);
    void *glib = dlopen("libglib-2.0.so.0", RTLD_NOW | RTLD_LOCAL);
    void *gobject = dlopen("libgobject-2.0.so.0", RTLD_NOW | RTLD_LOCAL);
    if (!gtk || !gdk || !pixbuf || !glib || !gobject) { loaded = -1; return 0; }
#define LOAD(field, library, symbol) do { \
    api.field = dlsym(library, symbol); \
    if (!api.field) { loaded = -1; return 0; } \
} while (0)
    LOAD(init_check, gtk, "gtk_init_check");
    LOAD(window_new, gtk, "gtk_window_new");
    LOAD(window_set_default_size, gtk, "gtk_window_set_default_size");
    LOAD(window_set_title, gtk, "gtk_window_set_title");
    LOAD(window_set_decorated, gtk, "gtk_window_set_decorated");
    LOAD(image_new, gtk, "gtk_image_new");
    LOAD(image_set_from_pixbuf, gtk, "gtk_image_set_from_pixbuf");
    LOAD(container_add, gtk, "gtk_container_add");
    LOAD(widget_show_all, gtk, "gtk_widget_show_all");
    LOAD(widget_destroy, gtk, "gtk_widget_destroy");
    LOAD(widget_get_window, gtk, "gtk_widget_get_window");
    LOAD(widget_queue_draw, gtk, "gtk_widget_queue_draw");
    LOAD(widget_get_scale_factor, gtk, "gtk_widget_get_scale_factor");
    LOAD(main_iteration_do, gtk, "gtk_main_iteration_do");
    LOAD(window_process_updates, gdk, "gdk_window_process_updates");
    LOAD(utf8_validate, glib, "g_utf8_validate");
    LOAD(object_ref_sink, gobject, "g_object_ref_sink");
    LOAD(object_unref, gobject, "g_object_unref");
    LOAD(pixbuf_new_from_data, pixbuf, "gdk_pixbuf_new_from_data");
    LOAD(pixbuf_get_from_window, gdk, "gdk_pixbuf_get_from_window");
    LOAD(pixbuf_get_pixels, pixbuf, "gdk_pixbuf_get_pixels");
    LOAD(pixbuf_get_rowstride, pixbuf, "gdk_pixbuf_get_rowstride");
    LOAD(pixbuf_get_n_channels, pixbuf, "gdk_pixbuf_get_n_channels");
    LOAD(pixbuf_get_width, pixbuf, "gdk_pixbuf_get_width");
    LOAD(pixbuf_get_height, pixbuf, "gdk_pixbuf_get_height");
#undef LOAD
    loaded = 1;
    return 1;
}

static uint16_t get_u16(const uint8_t *input)
{
    return (uint16_t)input[0] | (uint16_t)input[1] << 8;
}

static uint32_t get_u32(const uint8_t *input)
{
    return (uint32_t)input[0] | (uint32_t)input[1] << 8
        | (uint32_t)input[2] << 16 | (uint32_t)input[3] << 24;
}

static void put_u32(uint8_t *output, uint32_t value)
{
    output[0] = (uint8_t)value;
    output[1] = (uint8_t)(value >> 8);
    output[2] = (uint8_t)(value >> 16);
    output[3] = (uint8_t)(value >> 24);
}

static void release_pixels(unsigned char *pixels, void *data)
{
    (void)data;
    free(pixels);
}

static int64_t open_window(const uint8_t *input, size_t count,
    uint8_t *output, size_t capacity)
{
    if (session.window) return -EBUSY;
    if (count < 15 || capacity < 4) return -EINVAL;
    const uint32_t logical_width = get_u32(input + 1);
    const uint32_t logical_height = get_u32(input + 5);
    const uint16_t scale_top = get_u16(input + 9);
    const uint16_t scale_bottom = get_u16(input + 11);
    const uint16_t title_length = get_u16(input + 13);
    if (!logical_width || !logical_height || logical_width > 10000
        || logical_height > 10000 || !scale_top || scale_top > 1024
        || !scale_bottom || scale_bottom > 1024 || !title_length
        || title_length > 256 || count != 15u + title_length
        || memchr(input + 15, 0, title_length)) return -EINVAL;
    const uint64_t width = ((uint64_t)logical_width * scale_top + scale_bottom - 1) / scale_bottom;
    const uint64_t height = ((uint64_t)logical_height * scale_top + scale_bottom - 1) / scale_bottom;
    if (!width || !height || width > 10000 || height > 10000
        || width * height > 16777216) return -EINVAL;
    if (!load_api()) return -ENOSYS;
    if (!api.utf8_validate((const char *)input + 15, title_length, NULL)) return -EINVAL;
    if (!initialized) {
        if (!api.init_check(NULL, NULL)) return -ENODEV;
        owner_thread = pthread_self();
        initialized = 1;
    } else if (!pthread_equal(owner_thread, pthread_self())) return -EPERM;
    char title[257];
    memcpy(title, input + 15, title_length);
    title[title_length] = 0;
    GtkWidget *window = api.window_new(0);
    GtkWidget *image = api.image_new();
    if (!window || !image) {
        if (window) api.widget_destroy(window);
        if (image) api.widget_destroy(image);
        return -ENOMEM;
    }
    api.object_ref_sink(window);
    api.window_set_title(window, title);
    api.window_set_decorated(window, 0);
    api.window_set_default_size(window, (int)width, (int)height);
    api.container_add(window, image);
    session.window = window;
    session.image = image;
    session.width = (uint32_t)width;
    session.height = (uint32_t)height;
    session.id = ++next_window_id;
    api.widget_show_all(window);
    put_u32(output, session.id);
    return 4;
}

static int64_t present_window(const uint8_t *input, size_t count)
{
    if (!session.window) return -EBADF;
    if (count < 9) return -EINVAL;
    const uint32_t width = get_u32(input + 1);
    const uint32_t height = get_u32(input + 5);
    const uint64_t pixels = (uint64_t)width * height;
    if (width != session.width || height != session.height
        || pixels > 16777216 || count != 9u + pixels * 4u) return -EINVAL;
    unsigned char *copy = malloc((size_t)pixels * 4u);
    if (!copy) return -ENOMEM;
    memcpy(copy, input + 9, (size_t)pixels * 4u);
    // GDK_COLORSPACE_RGB is zero; the fourth channel is straight alpha.
    GdkPixbuf *frame = api.pixbuf_new_from_data(copy, 0, 1, 8,
        (int)width, (int)height, (int)width * 4, release_pixels, NULL);
    if (!frame) { free(copy); return -ENOMEM; }
    api.image_set_from_pixbuf(session.image, frame);
    api.object_unref(frame);
    api.widget_queue_draw(session.image);
    return 0;
}

static int64_t pump_window(void)
{
    if (!session.window) return -EBADF;
    for (unsigned iterations = 0; iterations < 32; ++iterations) {
        api.main_iteration_do(0);
    }
    GdkWindow *window = api.widget_get_window(session.window);
    if (window) api.window_process_updates(window, 1);
    return 0;
}

static int64_t capture_window(uint8_t *output, size_t capacity)
{
    if (!session.window) return -EBADF;
    const size_t required = (size_t)session.width * session.height * 4u;
    if (capacity < required) return -ENOBUFS;
    if (pump_window() < 0) return -EAGAIN;
    GdkWindow *window = api.widget_get_window(session.window);
    if (!window) return -EIO;
    GdkPixbuf *capture = api.pixbuf_get_from_window(window, 0, 0,
        (int)session.width, (int)session.height);
    if (!capture) return -EIO;
    const int width = api.pixbuf_get_width(capture);
    const int height = api.pixbuf_get_height(capture);
    const int channels = api.pixbuf_get_n_channels(capture);
    const int stride = api.pixbuf_get_rowstride(capture);
    const int native_scale = api.widget_get_scale_factor(session.window);
    unsigned char *pixels = api.pixbuf_get_pixels(capture);
    if (native_scale < 1 || native_scale > 8
        || width != (int)session.width * native_scale
        || height != (int)session.height * native_scale
        || (channels != 3 && channels != 4) || stride < width * channels || !pixels) {
        api.object_unref(capture);
        return -EIO;
    }
    // GTK may rasterize one logical image pixel to several device pixels.
    // Read one device sample per logical pixel for the frame parity probe.
    for (uint32_t y = 0; y < session.height; ++y) {
        for (uint32_t x = 0; x < session.width; ++x) {
            const unsigned char *source = pixels + (size_t)y * native_scale * (size_t)stride
                + (size_t)x * native_scale * channels;
            unsigned char *destination = output + ((size_t)y * session.width + x) * 4u;
            destination[0] = source[0];
            destination[1] = source[1];
            destination[2] = source[2];
            destination[3] = channels == 4 ? source[3] : 255;
        }
    }
    api.object_unref(capture);
    return (int64_t)required;
}

static int64_t close_window(void)
{
    if (!session.window) return 0;
    GtkWidget *window = session.window;
    memset(&session, 0, sizeof(session));
    api.widget_destroy(window);
    api.object_unref(window);
    return 0;
}

int64_t aila_bytes_v1(const uint8_t *input, size_t count,
    uint8_t *output, size_t capacity)
{
    if (!input || count < 1) return -EINVAL;
    if (initialized && !pthread_equal(owner_thread, pthread_self())) return -EPERM;
    if (input[0] == WINDOW_OPEN) return open_window(input, count, output, capacity);
    if (input[0] == WINDOW_PRESENT) return present_window(input, count);
    if (input[0] == WINDOW_PUMP && count == 1) return pump_window();
    if (input[0] == WINDOW_CAPTURE && count == 1) return capture_window(output, capacity);
    if (input[0] == WINDOW_CLOSE && count == 1) return close_window();
    return -EINVAL;
}
