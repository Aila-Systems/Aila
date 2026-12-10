#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#if defined(__GLIBC__)
#include <malloc.h>
#endif
#include "window-timers.h"
#include "window-wire.h"
// The native adapter toolchain compiles one translation unit per library.
#include "gpu-atlas.c"

typedef struct GtkWidget GtkWidget;
typedef struct GdkWindow GdkWindow;
typedef struct GdkDisplay GdkDisplay;
typedef struct GdkPixbuf GdkPixbuf;
typedef struct GdkEvent GdkEvent;
typedef struct GtkIMContext GtkIMContext;
typedef struct PangoAttrList PangoAttrList;
typedef struct GtkClipboard GtkClipboard;
typedef struct _cairo cairo_t;
typedef struct _cairo_surface cairo_surface_t;

enum { POINTER_EVENTS = 1 << 2 | 1 << 8 | 1 << 9 | 1 << 13,
    KEY_EVENTS = 1 << 10 | 1 << 11, FOCUS_EVENTS = 1 << 14,
    SCROLL_EVENTS = 1 << 21 | 1 << 23 };
enum { GDK_WHEEL_UP, GDK_WHEEL_DOWN, GDK_WHEEL_LEFT, GDK_WHEEL_RIGHT };
enum { GDK_LEAVE_NOTIFY = 11, GDK_CROSSING_UNGRAB = 2, GDK_NOTIFY_INFERIOR = 2 };
enum { WHEEL_PIXELS_PER_STEP = 40 };
enum { CAIRO_ARGB32 = 0 };
enum { SIGNAL_MATCH_DATA = 1 << 4 };

typedef struct { int x, y, width, height; } WindowRectangle;

static struct {
    int (*init_check)(int *, char ***);
    GtkWidget *(*window_new)(int);
    void (*window_set_default_size)(GtkWidget *, int, int);
    void (*window_set_title)(GtkWidget *, const char *);
    void (*window_set_decorated)(GtkWidget *, int);
    void (*window_present)(GtkWidget *);
    void (*window_close)(GtkWidget *);
    void (*window_iconify)(GtkWidget *);
    void (*window_deiconify)(GtkWidget *);
    void (*window_maximize)(GtkWidget *);
    void (*window_unmaximize)(GtkWidget *);
    void (*window_begin_move_drag)(GtkWidget *, int, int, int, uint32_t);
    void (*window_begin_resize_drag)(GtkWidget *, int, int, int, int, uint32_t);
    GtkWidget *(*overlay_new)(void);
    GtkWidget *(*drawing_area_new)(void);
    void (*overlay_add_overlay)(GtkWidget *, GtkWidget *);
    void (*overlay_set_overlay_pass_through)(GtkWidget *, GtkWidget *, int);
    void (*container_add)(GtkWidget *, GtkWidget *);
    void (*widget_show_all)(GtkWidget *);
    void (*widget_show)(GtkWidget *);
    void (*widget_hide)(GtkWidget *);
    void (*widget_destroy)(GtkWidget *);
    GdkWindow *(*widget_get_window)(GtkWidget *);
    void (*widget_queue_draw)(GtkWidget *);
    void (*widget_queue_draw_area)(GtkWidget *, int, int, int, int);
    void (*widget_set_can_focus)(GtkWidget *, int);
    void (*widget_add_events)(GtkWidget *, int);
    void (*widget_grab_focus)(GtkWidget *);
    int (*widget_get_allocated_width)(GtkWidget *);
    int (*widget_get_allocated_height)(GtkWidget *);
    int (*widget_get_scale_factor)(GtkWidget *);
    int (*main_iteration_do)(int);
    GuiTimeoutAdd timeout_add;
    GuiSourceRemove source_remove;
    void (*window_process_updates)(GdkWindow *, int);
    GdkDisplay *(*display_get_default)(void);
    void (*display_flush)(GdkDisplay *);
    unsigned long (*x11_window_get_type)(void);
    unsigned long (*wayland_window_get_type)(void);
    void (*wayland_window_announce_csd)(GdkWindow *);
    void (*wayland_window_announce_ssd)(GdkWindow *);
    int (*type_check_instance_is_a)(void *, unsigned long);
    int (*window_get_state)(GdkWindow *);
    unsigned long (*signal_connect_data)(void *, const char *, void (*)(void), void *, void *, int);
    unsigned (*signal_disconnect_matched)(void *, unsigned, unsigned, unsigned, void *, void *, void *);
    int (*event_get_coords)(const GdkEvent *, double *, double *);
    int (*event_get_event_type)(const GdkEvent *);
    int (*event_get_root_coords)(const GdkEvent *, double *, double *);
    uint32_t (*event_get_time)(const GdkEvent *);
    int (*event_get_button)(const GdkEvent *, unsigned *);
    int (*event_get_scroll_direction)(const GdkEvent *, int *);
    int (*event_get_scroll_deltas)(const GdkEvent *, double *, double *);
    int (*event_get_keyval)(const GdkEvent *, unsigned *);
    int (*event_get_state)(const GdkEvent *, unsigned *);
    const char *(*keyval_name)(unsigned);
    GtkIMContext *(*im_multicontext_new)(void);
    void (*im_set_client_window)(GtkIMContext *, GdkWindow *);
    void (*im_set_cursor_location)(GtkIMContext *, const WindowRectangle *);
    int (*im_filter_keypress)(GtkIMContext *, GdkEvent *);
    void (*im_focus_in)(GtkIMContext *);
    void (*im_focus_out)(GtkIMContext *);
    void (*im_reset)(GtkIMContext *);
    void (*im_get_preedit)(GtkIMContext *, char **, PangoAttrList **, int *);
    void (*pango_attr_unref)(PangoAttrList *);
    void (*glib_free)(void *);
    void *(*atom_intern_static_string)(const char *);
    GtkClipboard *(*clipboard_get)(void *);
    void (*clipboard_set_text)(GtkClipboard *, const char *, int);
    char *(*clipboard_wait_for_text)(GtkClipboard *);
    int (*utf8_validate)(const char *, long, const char **);
    void *(*object_ref_sink)(void *);
    void (*object_unref)(void *);
    GdkPixbuf *(*pixbuf_get_from_window)(GdkWindow *, int, int, int, int);
    cairo_surface_t *(*surface_create)(int, int, int);
    unsigned char *(*surface_data)(cairo_surface_t *);
    int (*surface_stride)(cairo_surface_t *);
    int (*surface_status)(cairo_surface_t *);
    void (*surface_set_device_scale)(cairo_surface_t *, double, double);
    void (*surface_flush)(cairo_surface_t *);
    void (*surface_mark_dirty_rectangle)(cairo_surface_t *, int, int, int, int);
    void (*surface_destroy)(cairo_surface_t *);
    void (*cairo_save)(cairo_t *);
    void (*cairo_restore)(cairo_t *);
    void (*cairo_set_source_rgb)(cairo_t *, double, double, double);
    void (*cairo_set_source_surface)(cairo_t *, cairo_surface_t *, double, double);
    void (*cairo_paint)(cairo_t *);
    unsigned char *(*pixbuf_get_pixels)(GdkPixbuf *);
    int (*pixbuf_get_rowstride)(GdkPixbuf *);
    int (*pixbuf_get_n_channels)(GdkPixbuf *);
    int (*pixbuf_get_width)(GdkPixbuf *);
    int (*pixbuf_get_height)(GdkPixbuf *);
} api;

static struct {
    GtkWidget *(*new_area)(void);
    void (*set_use_es)(GtkWidget *, int);
    void (*set_required_version)(GtkWidget *, int, int);
    void (*set_auto_render)(GtkWidget *, int);
    void (*make_current)(GtkWidget *);
    void *(*get_error)(GtkWidget *);
    void (*queue_render)(GtkWidget *);
    void (*show)(GtkWidget *);
    void (*hide)(GtkWidget *);
    void (*realize)(GtkWidget *);
    void (*clear_current)(void);
} gpu_api;

typedef struct {
    GtkWidget *area;
    GuiGpuAtlas *atlas;
    uint8_t *packet;
    size_t capacity, length;
    uint32_t width, height;
    uint64_t pending_id, drawn_id;
    uint8_t pending_caret[9];
    int enabled, fresh;
} WindowGpu;

typedef struct {
    cairo_surface_t *surface;
    uint32_t width, height, scale;
    uint64_t request, last_request;
} WindowCpu;

static int loaded;
static int initialized;
static pthread_t owner_thread;
typedef struct WindowSession WindowSession;
typedef struct {
    WindowSession *session;
    uint8_t kind;
} WindowSignal;

struct WindowSession {
    WindowSession *next;
    GtkWidget *window;
    GtkWidget *canvas;
    GtkWidget *image;
    GtkWidget *overlay;
    GtkIMContext *im;
    WindowGpu gpu;
    WindowCpu cpu;
    EventQueue events;
    GuiTimers timers;
    WindowSignal signals[7];
    unsigned signal_count;
    uint32_t width, height, id;
    uint32_t announced_width, announced_height;
    uint32_t resize_background;
    uint16_t scale_top, scale_bottom;
    uint32_t device_scale;
    int accept_resize;
    int reported_resize;
    int holding_frame;
    uint64_t last_gpu_presentation;
    int trace_presentation;
    int trace_memory;
    int32_t press_root_x, press_root_y;
    uint32_t press_button, press_time;
    int press_ready;
    const GdkEvent *last_native_event;
    uint32_t last_native_time;
    uint8_t last_native_kind;
    uint32_t last_native_detail, last_native_modifiers;
    int32_t last_native_x, last_native_y;
    int32_t last_native_root_x, last_native_root_y;
    int destroyed;
    int resetting_ime;
    int focused;
    int ime_focused;
    int caret_driven_ime;
    int caret_visible;
    int decorated;
};

static WindowSession *windows;
static WindowSession *legacy_window;
static WindowSession *selected_window;
static uint32_t next_window_id;
static uint32_t last_timer_id;

static WindowSession *window_by_id(uint32_t id)
{
    for (WindowSession *window = windows; window; window = window->next)
        if (window->id == id) return window;
    return NULL;
}

static WindowSignal *bind_signal(WindowSession *session, uint8_t kind)
{
    WindowSignal *signal = &session->signals[session->signal_count++];
    *signal = (WindowSignal){session, kind};
    return signal;
}

static int load_api(void)
{
    if (loaded) return loaded > 0;
    void *gtk = dlopen("libgtk-3.so.0", RTLD_NOW | RTLD_LOCAL);
    void *gdk = dlopen("libgdk-3.so.0", RTLD_NOW | RTLD_LOCAL);
    void *pixbuf = dlopen("libgdk_pixbuf-2.0.so.0", RTLD_NOW | RTLD_LOCAL);
    void *glib = dlopen("libglib-2.0.so.0", RTLD_NOW | RTLD_LOCAL);
    void *gobject = dlopen("libgobject-2.0.so.0", RTLD_NOW | RTLD_LOCAL);
    void *pango = dlopen("libpango-1.0.so.0", RTLD_NOW | RTLD_LOCAL);
    void *cairo = dlopen("libcairo.so.2", RTLD_NOW | RTLD_LOCAL);
    if (!gtk || !gdk || !pixbuf || !glib || !gobject || !pango || !cairo) {
        loaded = -1; return 0;
    }
#define LOAD(field, library, symbol) do { \
    api.field = dlsym(library, symbol); \
    if (!api.field) { loaded = -1; return 0; } \
} while (0)
    LOAD(init_check, gtk, "gtk_init_check");
    LOAD(window_new, gtk, "gtk_window_new");
    LOAD(window_set_default_size, gtk, "gtk_window_set_default_size");
    LOAD(window_set_title, gtk, "gtk_window_set_title");
    LOAD(window_set_decorated, gtk, "gtk_window_set_decorated");
    LOAD(window_present, gtk, "gtk_window_present");
    LOAD(window_close, gtk, "gtk_window_close");
    LOAD(window_iconify, gtk, "gtk_window_iconify");
    LOAD(window_deiconify, gtk, "gtk_window_deiconify");
    LOAD(window_maximize, gtk, "gtk_window_maximize");
    LOAD(window_unmaximize, gtk, "gtk_window_unmaximize");
    LOAD(window_begin_move_drag, gtk, "gtk_window_begin_move_drag");
    LOAD(window_begin_resize_drag, gtk, "gtk_window_begin_resize_drag");
    LOAD(overlay_new, gtk, "gtk_overlay_new");
    LOAD(drawing_area_new, gtk, "gtk_drawing_area_new");
    LOAD(overlay_add_overlay, gtk, "gtk_overlay_add_overlay");
    LOAD(overlay_set_overlay_pass_through, gtk, "gtk_overlay_set_overlay_pass_through");
    LOAD(container_add, gtk, "gtk_container_add");
    LOAD(widget_show_all, gtk, "gtk_widget_show_all");
    LOAD(widget_show, gtk, "gtk_widget_show");
    LOAD(widget_hide, gtk, "gtk_widget_hide");
    LOAD(widget_destroy, gtk, "gtk_widget_destroy");
    LOAD(widget_get_window, gtk, "gtk_widget_get_window");
    LOAD(widget_queue_draw, gtk, "gtk_widget_queue_draw");
    LOAD(widget_queue_draw_area, gtk, "gtk_widget_queue_draw_area");
    LOAD(widget_set_can_focus, gtk, "gtk_widget_set_can_focus");
    LOAD(widget_add_events, gtk, "gtk_widget_add_events");
    LOAD(widget_grab_focus, gtk, "gtk_widget_grab_focus");
    LOAD(widget_get_allocated_width, gtk, "gtk_widget_get_allocated_width");
    LOAD(widget_get_allocated_height, gtk, "gtk_widget_get_allocated_height");
    LOAD(widget_get_scale_factor, gtk, "gtk_widget_get_scale_factor");
    LOAD(main_iteration_do, gtk, "gtk_main_iteration_do");
    LOAD(timeout_add, glib, "g_timeout_add");
    LOAD(source_remove, glib, "g_source_remove");
    LOAD(window_process_updates, gdk, "gdk_window_process_updates");
    LOAD(display_get_default, gdk, "gdk_display_get_default");
    LOAD(display_flush, gdk, "gdk_display_flush");
    api.x11_window_get_type = dlsym(gdk, "gdk_x11_window_get_type");
    api.wayland_window_get_type = dlsym(gdk, "gdk_wayland_window_get_type");
    api.wayland_window_announce_csd = dlsym(gdk, "gdk_wayland_window_announce_csd");
    api.wayland_window_announce_ssd = dlsym(gdk, "gdk_wayland_window_announce_ssd");
    LOAD(type_check_instance_is_a, gobject, "g_type_check_instance_is_a");
    LOAD(window_get_state, gdk, "gdk_window_get_state");
    LOAD(signal_connect_data, gobject, "g_signal_connect_data");
    LOAD(signal_disconnect_matched, gobject, "g_signal_handlers_disconnect_matched");
    LOAD(event_get_coords, gdk, "gdk_event_get_coords");
    LOAD(event_get_event_type, gdk, "gdk_event_get_event_type");
    LOAD(event_get_root_coords, gdk, "gdk_event_get_root_coords");
    LOAD(event_get_time, gdk, "gdk_event_get_time");
    LOAD(event_get_button, gdk, "gdk_event_get_button");
    LOAD(event_get_scroll_direction, gdk, "gdk_event_get_scroll_direction");
    LOAD(event_get_scroll_deltas, gdk, "gdk_event_get_scroll_deltas");
    LOAD(event_get_keyval, gdk, "gdk_event_get_keyval");
    LOAD(event_get_state, gdk, "gdk_event_get_state");
    LOAD(keyval_name, gdk, "gdk_keyval_name");
    LOAD(im_multicontext_new, gtk, "gtk_im_multicontext_new");
    LOAD(im_set_client_window, gtk, "gtk_im_context_set_client_window");
    LOAD(im_set_cursor_location, gtk, "gtk_im_context_set_cursor_location");
    LOAD(im_filter_keypress, gtk, "gtk_im_context_filter_keypress");
    LOAD(im_focus_in, gtk, "gtk_im_context_focus_in");
    LOAD(im_focus_out, gtk, "gtk_im_context_focus_out");
    LOAD(im_reset, gtk, "gtk_im_context_reset");
    LOAD(im_get_preedit, gtk, "gtk_im_context_get_preedit_string");
    LOAD(pango_attr_unref, pango, "pango_attr_list_unref");
    LOAD(glib_free, glib, "g_free");
    LOAD(atom_intern_static_string, gdk, "gdk_atom_intern_static_string");
    LOAD(clipboard_get, gtk, "gtk_clipboard_get");
    LOAD(clipboard_set_text, gtk, "gtk_clipboard_set_text");
    LOAD(clipboard_wait_for_text, gtk, "gtk_clipboard_wait_for_text");
    LOAD(utf8_validate, glib, "g_utf8_validate");
    LOAD(object_ref_sink, gobject, "g_object_ref_sink");
    LOAD(object_unref, gobject, "g_object_unref");
    LOAD(pixbuf_get_from_window, gdk, "gdk_pixbuf_get_from_window");
    LOAD(surface_create, cairo, "cairo_image_surface_create");
    LOAD(surface_data, cairo, "cairo_image_surface_get_data");
    LOAD(surface_stride, cairo, "cairo_image_surface_get_stride");
    LOAD(surface_status, cairo, "cairo_surface_status");
    LOAD(surface_set_device_scale, cairo, "cairo_surface_set_device_scale");
    LOAD(surface_flush, cairo, "cairo_surface_flush");
    LOAD(surface_mark_dirty_rectangle, cairo, "cairo_surface_mark_dirty_rectangle");
    LOAD(surface_destroy, cairo, "cairo_surface_destroy");
    LOAD(cairo_save, cairo, "cairo_save");
    LOAD(cairo_restore, cairo, "cairo_restore");
    LOAD(cairo_set_source_rgb, cairo, "cairo_set_source_rgb");
    LOAD(cairo_set_source_surface, cairo, "cairo_set_source_surface");
    LOAD(cairo_paint, cairo, "cairo_paint");
    LOAD(pixbuf_get_pixels, pixbuf, "gdk_pixbuf_get_pixels");
    LOAD(pixbuf_get_rowstride, pixbuf, "gdk_pixbuf_get_rowstride");
    LOAD(pixbuf_get_n_channels, pixbuf, "gdk_pixbuf_get_n_channels");
    LOAD(pixbuf_get_width, pixbuf, "gdk_pixbuf_get_width");
    LOAD(pixbuf_get_height, pixbuf, "gdk_pixbuf_get_height");
#undef LOAD
    loaded = 1;
    return 1;
}

static uint64_t now_millis(void)
{
    struct timespec time;
    if (clock_gettime(CLOCK_MONOTONIC, &time)) return 0;
    return (uint64_t)time.tv_sec * 1000 + (uint64_t)time.tv_nsec / 1000000;
}

static WindowEvent *queue_event(WindowSession *session, WindowEvent event)
{
    event.at_millis = now_millis();
    return queue_window_event(&session->events, event);
}

static void disconnect_data(void *instance, void *data)
{
    api.signal_disconnect_matched(instance, SIGNAL_MATCH_DATA, 0, 0, NULL, NULL, data);
}

static int load_gpu_api(void)
{
    if (gpu_api.clear_current) return 1;
    void *gtk = dlopen("libgtk-3.so.0", RTLD_NOW | RTLD_LOCAL | RTLD_NOLOAD);
    void *gdk = dlopen("libgdk-3.so.0", RTLD_NOW | RTLD_LOCAL | RTLD_NOLOAD);
    if (!gtk || !gdk) {
        if (gtk) dlclose(gtk);
        if (gdk) dlclose(gdk);
        return 0;
    }
#define LOAD_GPU(field, library, symbol) gpu_api.field = dlsym(library, symbol)
    LOAD_GPU(new_area, gtk, "gtk_gl_area_new");
    LOAD_GPU(set_use_es, gtk, "gtk_gl_area_set_use_es");
    LOAD_GPU(set_required_version, gtk, "gtk_gl_area_set_required_version");
    LOAD_GPU(set_auto_render, gtk, "gtk_gl_area_set_auto_render");
    LOAD_GPU(make_current, gtk, "gtk_gl_area_make_current");
    LOAD_GPU(get_error, gtk, "gtk_gl_area_get_error");
    LOAD_GPU(queue_render, gtk, "gtk_gl_area_queue_render");
    LOAD_GPU(show, gtk, "gtk_widget_show");
    LOAD_GPU(hide, gtk, "gtk_widget_hide");
    LOAD_GPU(realize, gtk, "gtk_widget_realize");
    LOAD_GPU(clear_current, gdk, "gdk_gl_context_clear_current");
#undef LOAD_GPU
    dlclose(gdk);
    dlclose(gtk);
    if (gpu_api.new_area && gpu_api.set_use_es && gpu_api.set_required_version
        && gpu_api.set_auto_render && gpu_api.make_current && gpu_api.get_error
        && gpu_api.queue_render && gpu_api.show && gpu_api.hide && gpu_api.realize
        && gpu_api.clear_current) return 1;
    memset(&gpu_api, 0, sizeof(gpu_api));
    return 0;
}

static int64_t set_ime_cursor(WindowSession *session, const uint8_t *input, size_t count);

static int draw_resize_background(GtkWidget *canvas, cairo_t *cr, void *data)
{
    (void)canvas;
    WindowSession *session = data;
    const uint32_t color = session->resize_background;
    if (!session->holding_frame || (color & 255u) != 255u) return 0;
    api.cairo_save(cr);
    api.cairo_set_source_rgb(cr, ((color >> 24) & 255u) / 255.0,
        ((color >> 16) & 255u) / 255.0, ((color >> 8) & 255u) / 255.0);
    api.cairo_paint(cr);
    api.cairo_restore(cr);
    return 1;
}

static int draw_cpu_frame(GtkWidget *image, cairo_t *cr, void *data)
{
    (void)image;
    const WindowSession *session = data;
    if (!session->cpu.surface) return 0;
    api.cairo_save(cr);
    api.cairo_set_source_surface(cr, session->cpu.surface, 0, 0);
    api.cairo_paint(cr);
    api.cairo_restore(cr);
    return 0;
}

static void finish_frame(WindowSession *session, uint32_t background)
{
    session->resize_background = background;
    if (session->holding_frame) {
        session->holding_frame = 0;
        api.widget_queue_draw(session->window);
    }
}

static void lose_gpu(WindowSession *session)
{
    if (!session->gpu.enabled) return;
    session->gpu.enabled = 0;
    session->gpu.pending_id = 0;
    session->gpu.drawn_id = 0;
    if (!session->destroyed) {
        // A new GL framebuffer has no usable pixels until the CPU fallback arrives.
        session->holding_frame = 1;
        api.widget_queue_draw(session->canvas);
        if (session->trace_presentation) fprintf(stderr, "AILA_GUI_GPU_LOST\n");
        queue_event(session, (WindowEvent){ .kind = EVENT_GPU_LOST });
    }
}

static void draw_gpu_resize_background(WindowSession *session, uint32_t width, uint32_t height)
{
    const uint32_t color = session->resize_background;
    if (!session->holding_frame || (color & 255u) != 255u) return;
    uint8_t packet[FRAME_HEADER + COMMAND_HEADER], *cursor = packet;
    put_u32_at(&cursor, width);
    put_u32_at(&cursor, height);
    put_u32_at(&cursor, SOLID_RECT);
    put_u32_at(&cursor, 0);
    put_u32_at(&cursor, 0);
    put_u32_at(&cursor, width);
    put_u32_at(&cursor, height);
    put_u32_at(&cursor, color);
    gui_gpu_atlas_draw(session->gpu.atlas, packet, sizeof(packet), width, height, NULL);
}

static int render_gpu(GtkWidget *area, void *context, void *data)
{
    (void)context;
    WindowSession *session = data;
    WindowGpu *gpu = &session->gpu;
    if (!gpu->enabled) return 1;
    if (gpu_api.get_error(area)) { lose_gpu(session); return 1; }
    const uint32_t device_scale = (uint32_t)api.widget_get_scale_factor(area);
    const uint32_t width = (uint32_t)api.widget_get_allocated_width(area) * device_scale;
    const uint32_t height = (uint32_t)api.widget_get_allocated_height(area) * device_scale;
    if (!gpu->length || gpu->width != width || gpu->height != height) {
        draw_gpu_resize_background(session, width, height);
        return 1;
    }
    GuiGpuAtlasStats stats;
    const int result = gui_gpu_atlas_draw(gpu->atlas, gpu->packet, gpu->length, width, height,
        session->trace_memory ? &stats : NULL);
    if (result != 0) {
        lose_gpu(session);
        draw_gpu_resize_background(session, width, height);
        return 1;
    }
    if (gpu->fresh) {
        // The atlas validated the first command as an opaque, fullscreen fill.
        finish_frame(session, get_u32(gpu->packet + FRAME_HEADER + COMMAND_HEADER - 4));
    }
    if (gpu->fresh && session->trace_presentation) {
        fprintf(stderr, "AILA_GUI_GPU_PRESENT %u %u\n", width, height);
        fprintf(stderr, "AILA_GUI_PRESENT %u %u\n", width, height);
    }
    if (gpu->fresh && session->trace_memory) {
        fprintf(stderr, "AILA_GUI_MEMORY GPU %u %u %zu %zu %zu %zu %zu\n", width, height, gpu->capacity,
            stats.texture_bytes, stats.texture_upload_bytes, stats.vertex_bytes, stats.vertex_capacity_bytes);
    }
    const uint64_t presentation = gpu->pending_id;
    if (gpu->fresh) gpu->drawn_id = presentation;
    if (gpu->fresh && presentation) {
        queue_event(session, (WindowEvent){ .kind = EVENT_GPU_PRESENTED,
            .detail = (uint32_t)presentation, .modifiers = (uint32_t)(presentation >> 32) });
        set_ime_cursor(session, gpu->pending_caret, sizeof(gpu->pending_caret));
    }
    gpu->pending_id = 0;
    gpu->fresh = 0;
    return 1;
}

static void unrealize_gpu(GtkWidget *area, void *data)
{
    WindowSession *session = data;
    WindowGpu *gpu = &session->gpu;
    if (gpu->atlas) {
        gpu_api.make_current(area);
        gui_gpu_atlas_destroy(gpu->atlas, gpu_api.get_error(area) == NULL);
        gpu->atlas = NULL;
        gpu_api.clear_current();
    }
    lose_gpu(session);
}

static int64_t enable_gpu(WindowSession *session)
{
    if (!session->window || session->destroyed) return -EBADF;
    WindowGpu *gpu = &session->gpu;
    if (gpu->enabled) return 0;
    if (gpu->area || !load_gpu_api()) return -WINDOW_GPU_UNAVAILABLE;
    GtkWidget *area = gpu_api.new_area();
    if (!area) return -WINDOW_GPU_UNAVAILABLE;
    api.object_ref_sink(area);
    gpu_api.set_use_es(area, 1);
    gpu_api.set_required_version(area, 2, 0);
    gpu_api.set_auto_render(area, 0);
    api.overlay_add_overlay(session->overlay, area);
    api.overlay_set_overlay_pass_through(session->overlay, area, 1);
    api.signal_connect_data(area, "render", (void (*)(void))render_gpu, session, NULL, 0);
    api.signal_connect_data(area, "unrealize", (void (*)(void))unrealize_gpu, session, NULL, 0);
    gpu_api.show(area);
    gpu_api.realize(area);
    gpu_api.make_current(area);
    const int result = gpu_api.get_error(area) ? -WINDOW_GPU_UNAVAILABLE : gui_gpu_atlas_create(&gpu->atlas);
    gpu_api.clear_current();
    if (result != 0) {
        if (session->trace_presentation) {
            fprintf(stderr, "AILA_GUI_GPU_UNAVAILABLE %d\n", result);
        }
        api.widget_destroy(area);
        disconnect_data(area, session);
        api.object_unref(area);
        return -WINDOW_GPU_UNAVAILABLE;
    }
    gpu->area = area;
    gpu->enabled = 1;
    gpu_api.hide(area);
    return 0;
}

static int64_t present_gpu(WindowSession *session, const uint8_t *packet, size_t length,
    uint64_t presentation, const uint8_t *caret)
{
    if (!session->window || session->destroyed) return -EBADF;
    WindowGpu *gpu = &session->gpu;
    if (!gpu->enabled || !gpu->area) return -WINDOW_GPU_UNAVAILABLE;
    if (length < 8 || length > 16u * 1024u * 1024u) return -EINVAL;
    const uint32_t width = get_u32(packet), height = get_u32(packet + 4);
    if (width != session->width || height != session->height) return presentation ? -ESTALE : -EINVAL;
    if (presentation) {
        if (presentation > INT64_MAX || presentation <= session->last_gpu_presentation
            || (uint32_t)get_u16(caret) + get_u16(caret + 4) > width
            || (uint32_t)get_u16(caret + 2) + get_u16(caret + 6) > height) return -EINVAL;
    }
    if (length > gpu->capacity) {
        size_t capacity = gpu->capacity ? gpu->capacity : 4096;
        while (capacity < length) capacity *= 2;
        uint8_t *next = realloc(gpu->packet, capacity);
        if (!next) return -ENOMEM;
        gpu->packet = next;
        gpu->capacity = capacity;
    }
    memcpy(gpu->packet, packet, length);
    gpu->length = length;
    gpu->width = width;
    gpu->height = height;
    gpu->fresh = 1;
    gpu->pending_id = presentation;
    session->cpu.request = 0;
    if (presentation) {
        session->last_gpu_presentation = presentation;
        gpu->pending_caret[0] = WINDOW_IME_CURSOR;
        memcpy(gpu->pending_caret + 1, caret, 8);
    }
    gpu_api.show(gpu->area);
    gpu_api.queue_render(gpu->area);
    return 0;
}

static void release_gpu(WindowSession *session)
{
    WindowGpu *gpu = &session->gpu;
    gpu->enabled = 0;
    if (gpu->area) {
        api.widget_destroy(gpu->area);
        disconnect_data(gpu->area, session);
        api.object_unref(gpu->area);
    }
    gui_gpu_atlas_destroy(gpu->atlas, 0);
    free(gpu->packet);
    memset(gpu, 0, sizeof(*gpu));
}

// GTK can route one GdkEvent through the same toplevel signal twice when a
// windowless child is present. A duplicate must not activate a control twice.
static int first_native_event(WindowSession *session, const GdkEvent *input, const WindowEvent *event)
{
    if (!input) return 1;
    const uint32_t time = api.event_get_time(input);
    if (session->last_native_event == input && session->last_native_time == time
        && session->last_native_kind == event->kind
        && session->last_native_detail == event->detail
        && session->last_native_modifiers == event->modifiers
        && session->last_native_x == event->x && session->last_native_y == event->y
        && session->last_native_root_x == event->root_x
        && session->last_native_root_y == event->root_y) return 0;
    session->last_native_event = input;
    session->last_native_time = time;
    session->last_native_kind = event->kind;
    session->last_native_detail = event->detail;
    session->last_native_modifiers = event->modifiers;
    session->last_native_x = event->x;
    session->last_native_y = event->y;
    session->last_native_root_x = event->root_x;
    session->last_native_root_y = event->root_y;
    return 1;
}

static void on_resize(GtkWidget *window, void *allocation, void *data)
{
    (void)allocation;
    WindowSession *session = data;
    if (session->destroyed) return;
    const uint32_t width = (uint32_t)api.widget_get_allocated_width(window);
    const uint32_t height = (uint32_t)api.widget_get_allocated_height(window);
    const int device_scale = api.widget_get_scale_factor(window);
    const WindowScale scale = window_scale(session->scale_top * (uint32_t)device_scale, session->scale_bottom);
    if (device_scale < 1 || device_scale > 8 || !width || !height
        || !scale.top
        || (uint64_t)width * device_scale > 10000
        || (uint64_t)height * device_scale > 10000
        || (uint64_t)width * height * device_scale * device_scale > 16777216) {
        session->events.overflow = 1;
        return;
    }
    const int changed = session->width != width * (uint32_t)device_scale
        || session->height != height * (uint32_t)device_scale
        || session->device_scale != (uint32_t)device_scale;
    // Updating the image can cause a new size allocation with the same viewport.
    if (session->accept_resize && session->reported_resize && !changed) return;
    if (session->accept_resize && changed) {
        session->cpu.request = 0;
        WindowGpu *gpu = &session->gpu;
        if (gpu->pending_id) {
            gpu->length = 0;
            gpu->fresh = 0;
            gpu->pending_id = 0;
        }
        gpu->drawn_id = 0;
    }
    session->device_scale = (uint32_t)device_scale;
    if (session->accept_resize) {
        session->reported_resize = 1;
        session->width = width * session->device_scale;
        session->height = height * session->device_scale;
        if (changed) {
            // The CPU image stays anchored over the canvas. A resized GL area
            // has a new framebuffer and redraws its background until a matching packet arrives.
            session->holding_frame = 1;
            if (session->gpu.enabled && session->gpu.area) gpu_api.queue_render(session->gpu.area);
            api.widget_queue_draw(session->canvas);
        }
    }
    queue_event(session, (WindowEvent){ .kind = EVENT_RESIZED,
        .width = (uint32_t)(((uint64_t)width * session->scale_bottom + session->scale_top - 1) / session->scale_top),
        .height = (uint32_t)(((uint64_t)height * session->scale_bottom + session->scale_top - 1) / session->scale_top),
        .surface_width = width * session->device_scale,
        .surface_height = height * session->device_scale,
        .scale = scale });
}

static void on_scale_changed(GtkWidget *window, void *property, void *data)
{
    (void)property;
    on_resize(window, NULL, data);
}

static int on_delete(GtkWidget *window, GdkEvent *event, void *data)
{
    (void)window;
    WindowSession *session = data;
    const WindowEvent request = { .kind = EVENT_CLOSE_REQUESTED };
    if (!first_native_event(session, event, &request)) return 1;
    queue_event(session, request);
    return 1;
}

static void on_destroy(GtkWidget *window, void *data)
{
    (void)window;
    WindowSession *session = data;
    session->destroyed = 1;
    gui_timers_clear(&session->timers, api.source_remove);
    queue_event(session, (WindowEvent){ .kind = EVENT_CLOSED });
}

static void emit_timer(void *context, uint32_t id)
{
    WindowSession *session = context;
    queue_event(session, (WindowEvent){ .kind = EVENT_TIMER_FIRED, .detail = id });
}

static int on_key(GtkWidget *window, GdkEvent *input, void *data)
{
    (void)window;
    const WindowSignal *signal = data;
    WindowSession *session = signal->session;
    const uint8_t kind = signal->kind;
    unsigned keyval = 0, modifiers = 0;
    if (!api.event_get_keyval(input, &keyval)) return 0;
    api.event_get_state(input, &modifiers);
    WindowEvent event = { .kind = kind,
        .detail = keyval, .modifiers = modifiers };
    if (!first_native_event(session, input, &event)) return 0;
    const char *name = api.keyval_name(keyval);
    if (name && strlen(name) < sizeof(event.key)) strcpy(event.key, name);
    if (!event.key[0]) snprintf(event.key, sizeof(event.key), "Key_0x%08x", keyval);
    WindowEvent *queued = queue_event(session, event);
    const int handled = session->im && (!session->caret_driven_ime || session->caret_visible)
        && api.im_filter_keypress(session->im, input);
    // Keep the key before any preedit/commit events queued by the filter.
    if (queued) queued->x = handled;
    return handled;
}

static void on_commit(GtkIMContext *im, const char *content, void *data)
{
    (void)im;
    WindowSession *session = data;
    if (session->resetting_ime || !content || !*content) return;
    const size_t length = strlen(content);
    if (length >= sizeof(((WindowEvent *)0)->text)) { session->events.overflow = 1; return; }
    WindowEvent event = { .kind = EVENT_TEXT_COMMITTED };
    memcpy(event.text, content, length + 1);
    queue_event(session, event);
}

static void on_preedit_changed(GtkIMContext *im, void *data)
{
    WindowSession *session = data;
    if (session->resetting_ime) return;
    char *content = NULL;
    PangoAttrList *attributes = NULL;
    int cursor = 0;
    api.im_get_preedit(im, &content, &attributes, &cursor);
    if (content) {
        const size_t length = strlen(content);
        if (length >= sizeof(((WindowEvent *)0)->text)) session->events.overflow = 1;
        else {
            WindowEvent event = { .kind = EVENT_COMPOSITION_CHANGED, .detail = (uint32_t)cursor };
            memcpy(event.text, content, length + 1);
            queue_event(session, event);
        }
    }
    if (attributes) api.pango_attr_unref(attributes);
    if (content) api.glib_free(content);
}

static void on_preedit_end(GtkIMContext *im, void *data)
{
    (void)im;
    WindowSession *session = data;
    if (!session->resetting_ime) queue_event(session, (WindowEvent){ .kind = EVENT_COMPOSITION_ENDED });
}

static void announce_window_frame(WindowSession *session, GdkWindow *native)
{
    if (!native || !api.wayland_window_get_type
        || !api.type_check_instance_is_a(native, api.wayland_window_get_type())) return;
    void (*announce)(GdkWindow *) = session->decorated
        ? api.wayland_window_announce_ssd : api.wayland_window_announce_csd;
    if (announce) announce(native);
}

static void on_realize(GtkWidget *window, void *data)
{
    WindowSession *session = data;
    GdkWindow *native = api.widget_get_window(window);
    if (session->im) api.im_set_client_window(session->im, native);
    announce_window_frame(session, native);
}

static void set_ime_focus(WindowSession *session, int focused)
{
    if (session->ime_focused == focused) return;
    session->ime_focused = focused;
    if (focused) api.im_focus_in(session->im);
    else api.im_focus_out(session->im);
}

static int on_focus(GtkWidget *window, GdkEvent *event, void *data)
{
    (void)window;
    const WindowSignal *signal = data;
    WindowSession *session = signal->session;
    const uint8_t kind = signal->kind;
    const WindowEvent focus = { .kind = kind };
    if (!first_native_event(session, event, &focus)) return 0;
    session->focused = kind == EVENT_FOCUS_ENTERED;
    set_ime_focus(session, session->focused && (!session->caret_driven_ime || session->caret_visible));
    queue_event(session, focus);
    return 0;
}

static int on_pointer(GtkWidget *window, GdkEvent *input, void *data)
{
    (void)window;
    const WindowSignal *signal = data;
    WindowSession *session = signal->session;
    const uint8_t kind = signal->kind;
    if (kind == EVENT_POINTER_DOWN
        && api.event_get_event_type(input) != 4) return 0;
    double x = 0, y = 0;
    unsigned button = 0, modifiers = 0;
    double root_x = 0, root_y = 0;
    if (!api.event_get_coords(input, &x, &y)) return 0;
    api.event_get_root_coords(input, &root_x, &root_y);
    api.event_get_button(input, &button);
    api.event_get_state(input, &modifiers);
    const WindowEvent event = { .kind = kind,
        .x = (int32_t)(x * session->scale_bottom / session->scale_top),
        .y = (int32_t)(y * session->scale_bottom / session->scale_top),
        .detail = button, .modifiers = modifiers,
        .root_x = (int32_t)root_x, .root_y = (int32_t)root_y,
        .native_time = api.event_get_time(input) };
    if (!first_native_event(session, input, &event)) return 0;
    queue_event(session, event);
    return 0;
}

// Public GTK3 GdkEventCrossing prefix. The adapter loads GTK at runtime.
typedef struct {
    int type;
    GdkWindow *window;
    int8_t send_event;
    GdkWindow *subwindow;
    uint32_t time;
    double x, y, x_root, y_root;
    int mode, detail;
} GdkCrossingEvent;

static int is_x11_ungrab_to_child(GtkWidget *window, const GdkEvent *input)
{
    GdkWindow *native = api.widget_get_window(window);
    if (!native || !api.x11_window_get_type
        || !api.type_check_instance_is_a(native, api.x11_window_get_type())
        || api.event_get_event_type(input) != GDK_LEAVE_NOTIFY) return 0;

    GdkCrossingEvent crossing;
    memcpy(&crossing, input, sizeof(crossing));
    // Releasing an implicit click grab can cross into a child while the
    // pointer stays inside the same client. Keep its current hover state.
    return crossing.window == native && !crossing.send_event
        && crossing.mode == GDK_CROSSING_UNGRAB && crossing.detail == GDK_NOTIFY_INFERIOR
        && crossing.x >= 0 && crossing.x < api.widget_get_allocated_width(window)
        && crossing.y >= 0 && crossing.y < api.widget_get_allocated_height(window);
}

static int on_pointer_leave(GtkWidget *window, GdkEvent *input, void *data)
{
    if (is_x11_ungrab_to_child(window, input)) return 0;
    WindowSession *session = data;
    const WindowEvent event = { .kind = EVENT_POINTER_LEAVE };
    if (first_native_event(session, input, &event)) queue_event(session, event);
    return 0;
}

static int32_t wheel_pixels(double delta)
{
    const double pixels = delta * WHEEL_PIXELS_PER_STEP;
    if (pixels >= INT32_MAX) return INT32_MAX;
    if (pixels <= INT32_MIN) return INT32_MIN;
    if (pixels != pixels) return 0;
    return (int32_t)(pixels + (pixels < 0 ? -0.5 : 0.5));
}

static int on_wheel(GtkWidget *window, GdkEvent *input, void *data)
{
    (void)window;
    WindowSession *session = data;
    double x = 0, y = 0, dx = 0, dy = 0;
    if (!api.event_get_coords(input, &x, &y)) return 0;
    if (!api.event_get_scroll_deltas(input, &dx, &dy)) {
        int direction = 0;
        if (!api.event_get_scroll_direction(input, &direction)) return 0;
        switch (direction) {
        case GDK_WHEEL_UP: dy = -1; break;
        case GDK_WHEEL_DOWN: dy = 1; break;
        case GDK_WHEEL_LEFT: dx = -1; break;
        case GDK_WHEEL_RIGHT: dx = 1; break;
        default: return 0;
        }
    }
    const int32_t wheel_x = wheel_pixels(dx), wheel_y = wheel_pixels(dy);
    if (!wheel_x && !wheel_y) return 1;
    unsigned modifiers = 0;
    api.event_get_state(input, &modifiers);
    queue_event(session, (WindowEvent){ .kind = EVENT_WHEEL,
        .x = (int32_t)(x * session->scale_bottom / session->scale_top),
        .y = (int32_t)(y * session->scale_bottom / session->scale_top),
        .wheel_x = wheel_x, .wheel_y = wheel_y, .modifiers = modifiers });
    return 1;
}

static int64_t report_surface(WindowSession *session, WindowScale scale, uint8_t *output, size_t capacity)
{
    session->announced_width = session->width;
    session->announced_height = session->height;
    return encode_window_open(output, capacity, session->id, session->device_scale, session->width, session->height, scale);
}

static int64_t dequeue_event(WindowSession *session, uint8_t *output, size_t capacity)
{
    if (!session->window) return -EBADF;
    EventQueue *queue = &session->events;
    for (;;) {
        if (!queue->length || queue->overflow) break;
        const WindowEvent *front = &queue->entries[queue->head];
        const WindowScale scale = window_scale(session->scale_top * session->device_scale, session->scale_bottom);
        const int stale_resize = front->kind == EVENT_RESIZED && (front->surface_width != session->width
            || front->surface_height != session->height || !same_window_scale(front->scale, scale));
        const int stale_gpu = front->kind == EVENT_GPU_PRESENTED && (session->destroyed || !session->gpu.enabled
            || (front->detail | (uint64_t)front->modifiers << 32) != session->gpu.drawn_id);
        if (!stale_resize && !stale_gpu) break;
        queue->head = (queue->head + 1) % 64;
        --queue->length;
    }
    if (queue->overflow) { queue->overflow = 0; return -ENOBUFS; }
    if (!queue->length) return session->destroyed ? -EBADF : 0;
    const WindowEvent *event = &queue->entries[queue->head];
    const int64_t length = encode_window_event(event, session->id,
        window_scale(session->scale_top * session->device_scale, session->scale_bottom), output, capacity);
    if (length < 0) return length;
    if (event->kind == EVENT_RESIZED) {
        session->announced_width = event->surface_width;
        session->announced_height = event->surface_height;
    }
    session->press_ready = event->kind == EVENT_POINTER_DOWN && event->detail != 0;
    if (session->press_ready) {
        session->press_root_x = event->root_x;
        session->press_root_y = event->root_y;
        session->press_button = event->detail;
        session->press_time = event->native_time;
    }
    queue->head = (queue->head + 1) % 64;
    --queue->length;
    return length;
}

static int event_wait_expired(void *data)
{
    *(int *)data = 1;
    return 0;
}

static int64_t wait_event(WindowSession *session, uint8_t *output, size_t capacity, int timeout)
{
    int64_t result = dequeue_event(session, output, capacity);
    if (result) return result;
    if (!timeout) {
        api.main_iteration_do(0);
        return dequeue_event(session, output, capacity);
    }
    int expired = 0;
    const unsigned source = timeout < 0 ? 0 : api.timeout_add((unsigned)timeout, event_wait_expired, &expired);
    if (timeout > 0 && !source) return -ENOMEM;
    while (!result && !expired) {
        api.main_iteration_do(1);
        result = dequeue_event(session, output, capacity);
    }
    if (source && !expired) api.source_remove(source);
    return result;
}


static void destroy_window_widgets(WindowSession *session)
{
    disconnect_data(session->canvas, session);
    disconnect_data(session->image, session);
    api.widget_destroy(session->window);
    disconnect_data(session->window, session);
    for (unsigned index = 0; index < session->signal_count; ++index)
        disconnect_data(session->window, &session->signals[index]);
    disconnect_data(session->im, session);
    api.object_unref(session->canvas);
    api.object_unref(session->image);
    api.object_unref(session->window);
    api.object_unref(session->im);
}

static int64_t open_window(const uint8_t *input, size_t count,
    uint8_t *output, size_t capacity)
{
    const int legacy = input[0] == WINDOW_OPEN;
    if (legacy && legacy_window) return -EBUSY;
    if (count < 15 || !output || capacity < WINDOW_OPEN_REPLY) return -EINVAL;
    const uint32_t logical_width = get_u32(input + 1);
    const uint32_t logical_height = get_u32(input + 5);
    const uint16_t scale_top = get_u16(input + 9);
    const uint16_t scale_bottom = get_u16(input + 11);
    const uint16_t title_length = get_u16(input + 13);
    if (!logical_width || !logical_height || logical_width > 10000
        || logical_height > 10000 || !scale_top || scale_top > 1024
        || !scale_bottom || scale_bottom > 1024 || !title_length
        || title_length > 256 || count != 15u + title_length + !legacy
        || memchr(input + 15, 0, title_length)) return -EINVAL;
    const unsigned decorated = legacy ? 0u : input[15 + title_length];
    if (decorated > 1) return -EINVAL;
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
    if (next_window_id == UINT32_MAX) return -EOVERFLOW;
    WindowSession *session = calloc(1, sizeof(*session));
    if (!session) return -ENOMEM;
    GtkIMContext *im = api.im_multicontext_new();
    if (!im) { free(session); return -ENOMEM; }
    GtkWidget *window = api.window_new(0);
    GtkWidget *overlay = api.overlay_new();
    GtkWidget *canvas = api.drawing_area_new();
    GtkWidget *image = api.drawing_area_new();
    if (!window || !overlay || !canvas || !image) {
        GtkWidget *widgets[] = { window, overlay, canvas, image };
        for (size_t i = 0; i < sizeof(widgets) / sizeof(*widgets); ++i) {
            if (!widgets[i]) continue;
            api.object_ref_sink(widgets[i]);
            api.widget_destroy(widgets[i]);
            api.object_unref(widgets[i]);
        }
        api.object_unref(im);
        free(session);
        return -ENOMEM;
    }
    api.object_ref_sink(window);
    api.object_ref_sink(canvas);
    api.object_ref_sink(image);
    api.window_set_title(window, title);
    api.window_set_decorated(window, decorated);
    api.window_set_default_size(window, (int)width, (int)height);
    api.widget_set_can_focus(window, 1);
    api.widget_add_events(window, POINTER_EVENTS | KEY_EVENTS | FOCUS_EVENTS | SCROLL_EVENTS);
    // The last frame's dimensions must not constrain the next window size.
    // GtkOverlay measures only its main child, which has no intrinsic size.
    api.container_add(window, overlay);
    api.container_add(overlay, canvas);
    api.overlay_add_overlay(overlay, image);
    api.overlay_set_overlay_pass_through(overlay, image, 1);
    session->window = window;
    session->canvas = canvas;
    session->image = image;
    session->overlay = overlay;
    session->im = im;
    session->decorated = decorated;
    session->width = (uint32_t)width;
    session->height = (uint32_t)height;
    session->scale_top = scale_top;
    session->scale_bottom = scale_bottom;
    session->device_scale = 1;
    const char *trace_presentation = getenv("AILA_GUI_TRACE_PRESENT");
    session->trace_presentation = trace_presentation && strcmp(trace_presentation, "1") == 0;
    const char *trace_memory = getenv("AILA_GUI_TRACE_MEMORY");
    session->trace_memory = trace_memory && strcmp(trace_memory, "1") == 0;
    session->id = ++next_window_id;
#define CONNECT(instance, signal, callback, user) \
    api.signal_connect_data(instance, signal, (void (*)(void))callback, user, NULL, 0)
    CONNECT(window, "delete-event", on_delete, session);
    CONNECT(window, "destroy", on_destroy, session);
    CONNECT(window, "size-allocate", on_resize, session);
    CONNECT(canvas, "draw", draw_resize_background, session);
    CONNECT(image, "draw", draw_cpu_frame, session);
    CONNECT(window, "notify::scale-factor", on_scale_changed, session);
    CONNECT(window, "realize", on_realize, session);
    CONNECT(window, "focus-in-event", on_focus, bind_signal(session, EVENT_FOCUS_ENTERED));
    CONNECT(window, "focus-out-event", on_focus, bind_signal(session, EVENT_FOCUS_LEFT));
    CONNECT(window, "key-press-event", on_key, bind_signal(session, EVENT_KEY_DOWN));
    CONNECT(window, "key-release-event", on_key, bind_signal(session, EVENT_KEY_UP));
    CONNECT(window, "motion-notify-event", on_pointer, bind_signal(session, EVENT_POINTER_MOVE));
    CONNECT(window, "leave-notify-event", on_pointer_leave, session);
    CONNECT(window, "button-press-event", on_pointer, bind_signal(session, EVENT_POINTER_DOWN));
    CONNECT(window, "button-release-event", on_pointer, bind_signal(session, EVENT_POINTER_UP));
    CONNECT(window, "scroll-event", on_wheel, session);
    CONNECT(im, "commit", on_commit, session);
    CONNECT(im, "preedit-changed", on_preedit_changed, session);
    CONNECT(im, "preedit-end", on_preedit_end, session);
#undef CONNECT
    queue_event(session, (WindowEvent){ .kind = EVENT_OPENED });
    api.widget_show_all(window);
    api.window_present(window);
    api.widget_grab_focus(window);
    const int device_scale = api.widget_get_scale_factor(window);
    const WindowScale scale = window_scale(scale_top * (uint32_t)device_scale, scale_bottom);
    if (device_scale < 1 || device_scale > 8
        || !scale.top
        || width * (uint64_t)device_scale > 10000
        || height * (uint64_t)device_scale > 10000
        || width * height * (uint64_t)device_scale * device_scale > 16777216) {
        session->destroyed = 1;
        destroy_window_widgets(session);
        free(session);
        return -EINVAL;
    }
    session->device_scale = (uint32_t)device_scale;
    session->width = (uint32_t)(width * session->device_scale);
    session->height = (uint32_t)(height * session->device_scale);
    // Ignore GTK bootstrap allocations, but accept a real resize before the first frame.
    session->accept_resize = 1;
    session->next = windows;
    windows = session;
    if (legacy) legacy_window = session;
    return report_surface(session, scale, output, capacity);
}

static uint32_t rgba_word(const uint8_t *pixel)
{
    return (uint32_t)pixel[0] << 24 | (uint32_t)pixel[1] << 16 | (uint32_t)pixel[2] << 8 | pixel[3];
}

static void write_cpu_rows(unsigned char *pixels, int stride, WindowRectangle area, const uint8_t *rgba)
{
    for (int y = 0; y < area.height; ++y) {
        uint32_t *target = (uint32_t *)(pixels + (size_t)(area.y + y) * stride) + area.x;
        for (int x = 0; x < area.width; ++x, rgba += 4) {
            const uint32_t alpha = rgba[3];
            const uint32_t red = (rgba[0] * alpha + 127u) / 255u;
            const uint32_t green = (rgba[1] * alpha + 127u) / 255u;
            const uint32_t blue = (rgba[2] * alpha + 127u) / 255u;
            target[x] = alpha << 24 | red << 16 | green << 8 | blue;
        }
    }
}

static void write_cpu_pixels(cairo_surface_t *surface, const WindowRectangle area, const uint8_t *rgba)
{
    api.surface_flush(surface);
    write_cpu_rows(api.surface_data(surface), api.surface_stride(surface), area, rgba);
    api.surface_mark_dirty_rectangle(surface, area.x, area.y, area.width, area.height);
}

static int64_t present_window(WindowSession *session, const uint8_t *input, size_t count, int tracked)
{
    if (!session->window) return -EBADF;
    const size_t header = tracked ? WINDOW_TRACKED_CPU_HEADER : 9u;
    if (count < header) return -EINVAL;
    const uint32_t width = tracked ? get_u16(input + 1) : get_u32(input + 1);
    const uint32_t height = tracked ? get_u16(input + 3) : get_u32(input + 5);
    const uint64_t request = tracked ? get_u64(input + 5) : 0;
    const uint64_t pixels = (uint64_t)width * height;
    if (!width || !height || pixels > 16777216 || count != header + pixels * 4u) return -EINVAL;
    WindowCpu *cpu = &session->cpu;
    if (tracked) {
        if (!request || request > INT64_MAX) return -EINVAL;
        if (request <= cpu->last_request) return -WINDOW_STALE_FRAME;
    }
    if (width != session->width || height != session->height) {
        // GTK has resized the surface before the caller received the new geometry.
        if (tracked || (width == session->announced_width && height == session->announced_height))
            return -WINDOW_STALE_FRAME;
        return -EINVAL;
    }

    if (!cpu->surface || cpu->width != width || cpu->height != height || cpu->scale != session->device_scale) {
        cairo_surface_t *surface = api.surface_create(CAIRO_ARGB32, (int)width, (int)height);
        if (!surface) return -ENOMEM;
        if (api.surface_status(surface)) {
            api.surface_destroy(surface);
            return -ENOMEM;
        }
        api.surface_set_device_scale(surface, session->device_scale, session->device_scale);
        if (cpu->surface) api.surface_destroy(cpu->surface);
        cpu->surface = surface;
        cpu->width = width;
        cpu->height = height;
        cpu->scale = session->device_scale;
    }
    write_cpu_pixels(cpu->surface, (WindowRectangle){ 0, 0, (int)width, (int)height }, input + header);
    cpu->request = request;
    if (tracked) cpu->last_request = request;
    if (session->gpu.area) release_gpu(session);
    finish_frame(session, rgba_word(input + header + (pixels - 1) * 4));
    api.widget_queue_draw(session->image);
    if (session->trace_presentation) {
        fprintf(stderr, "AILA_GUI_CPU_PRESENT %u %u\n", width, height);
        fprintf(stderr, "AILA_GUI_PRESENT %u %u\n", width, height);
    }
    if (session->trace_memory) {
        fprintf(stderr, "AILA_GUI_MEMORY CPU %u %u %zu 0 0 0 0\n", width, height, (size_t)pixels * 4);
    }
    return 0;
}

static int64_t present_cpu_patch(WindowSession *session, const uint8_t *input, size_t count)
{
    if (!session->window || session->destroyed) return -EBADF;
    if (count < WINDOW_CPU_PATCH_HEADER) return -EINVAL;
    const uint32_t width = get_u16(input + 1), height = get_u16(input + 3);
    const uint32_t x = get_u16(input + 5), y = get_u16(input + 7);
    const uint32_t columns = get_u16(input + 9), rows = get_u16(input + 11);
    const uint64_t base = get_u64(input + 13), request = get_u64(input + 21);
    const uint64_t pixels = (uint64_t)columns * rows;
    const uint32_t right = x + columns, bottom = y + rows;
    const uint8_t *caret = input + 29;
    if (!width || !height || !base || request <= base || request > INT64_MAX
        || right > width || bottom > height || (!pixels && (x || y || columns || rows))
        || count != WINDOW_CPU_PATCH_HEADER + pixels * 4u
        || (uint32_t)get_u16(caret) + get_u16(caret + 4) > width
        || (uint32_t)get_u16(caret + 2) + get_u16(caret + 6) > height) return -EINVAL;

    WindowCpu *cpu = &session->cpu;
    if (width != session->width || height != session->height || !cpu->surface || cpu->request != base
        || cpu->width != width || cpu->height != height || cpu->scale != session->device_scale
        || session->holding_frame) return -WINDOW_STALE_FRAME;
    if (pixels) {
        const uint8_t *rgba = input + WINDOW_CPU_PATCH_HEADER;
        write_cpu_pixels(cpu->surface, (WindowRectangle){ (int)x, (int)y, (int)columns, (int)rows }, rgba);
        if (right == width && bottom == height) session->resize_background = rgba_word(rgba + (pixels - 1) * 4);
        const uint32_t scale = cpu->scale;
        api.widget_queue_draw_area(session->image, (int)(x / scale), (int)(y / scale),
            (int)((right + scale - 1) / scale - x / scale), (int)((bottom + scale - 1) / scale - y / scale));
        if (session->trace_presentation) {
            fprintf(stderr, "AILA_GUI_CPU_PATCH %u %u %u %u %u %u\n", width, height, x, y, columns, rows);
            fprintf(stderr, "AILA_GUI_PRESENT %u %u\n", width, height);
        }
    }
    cpu->request = request;
    cpu->last_request = request;
    uint8_t cursor[9] = { WINDOW_IME_CURSOR };
    memcpy(cursor + 1, caret, 8);
    return set_ime_cursor(session, cursor, sizeof(cursor));
}

static int64_t present_cpu_scroll(WindowSession *session, const uint8_t *input, size_t count)
{
    if (!session->window || session->destroyed) return -EBADF;
    if (count < WINDOW_CPU_PATCH_HEADER) return -EINVAL;
    const uint32_t width = get_u16(input + 1), height = get_u16(input + 3);
    const WindowScale requested = { get_u16(input + 5), get_u16(input + 7) };
    const uint64_t base = get_u64(input + 9), request = get_u64(input + 17);
    const uint64_t encoded = get_u64(input + 25);
    const int backward = encoded > INT64_MAX;
    const uint64_t magnitude = backward ? 0u - encoded : encoded;
    if (!width || !height || !requested.top || !requested.bottom || !base || request <= base
        || request > INT64_MAX || magnitude == 0 || magnitude >= height || get_u32(input + 33) != 0
        || count != WINDOW_CPU_PATCH_HEADER + (uint64_t)width * magnitude * 4u) return -EINVAL;

    WindowCpu *cpu = &session->cpu;
    const WindowScale current = window_scale(session->scale_top * session->device_scale, session->scale_bottom);
    if (width != session->width || height != session->height || !same_window_scale(requested, current)
        || !cpu->surface || cpu->request != base || request <= cpu->last_request
        || cpu->width != width || cpu->height != height || cpu->scale != session->device_scale
        || session->holding_frame || session->gpu.enabled || session->caret_visible) return -WINDOW_STALE_FRAME;

    const uint32_t rows = (uint32_t)magnitude, overlap = height - rows;
    const uint8_t *strip = input + WINDOW_CPU_PATCH_HEADER;
    api.surface_flush(cpu->surface);
    unsigned char *pixels = api.surface_data(cpu->surface);
    const int stride = api.surface_stride(cpu->surface);
    if (api.surface_status(cpu->surface) || !pixels || stride < (int)width * 4) return -EIO;
    uint32_t background;
    if (backward) {
        uint32_t bottom;
        memcpy(&bottom, pixels + (size_t)(overlap - 1) * stride + (width - 1) * 4u, sizeof(bottom));
        if ((bottom >> 24) != 255u) return -WINDOW_STALE_FRAME;
        background = bottom << 8 | 255u;
        memmove(pixels + (size_t)rows * stride, pixels, (size_t)overlap * stride);
    } else {
        background = rgba_word(strip + ((size_t)width * rows - 1) * 4u);
        memmove(pixels, pixels + (size_t)rows * stride, (size_t)overlap * stride);
    }
    const WindowRectangle stripe = { 0, backward ? 0 : (int)overlap, (int)width, (int)rows };
    write_cpu_rows(pixels, stride, stripe, strip);
    api.surface_mark_dirty_rectangle(cpu->surface, 0, 0, (int)width, (int)height);
    cpu->request = request;
    cpu->last_request = request;
    finish_frame(session, background);
    api.widget_queue_draw(session->image);
    if (session->trace_presentation) {
        fprintf(stderr, "AILA_GUI_CPU_SCROLL %u %u %d\n", width, height, backward ? -(int)rows : (int)rows);
        fprintf(stderr, "AILA_GUI_PRESENT %u %u\n", width, height);
    }
    return 0;
}

static int64_t pump_window(WindowSession *session)
{
    if (!session->window) return -EBADF;
    for (unsigned iterations = 0; iterations < 32; ++iterations) {
        api.main_iteration_do(0);
    }
    GdkWindow *window = api.widget_get_window(session->window);
    if (window) api.window_process_updates(window, 1);
    return 0;
}

static int64_t capture_window(WindowSession *session, uint8_t *output, size_t capacity)
{
    if (!session->window) return -EBADF;
    const size_t required = (size_t)session->width * session->height * 4u;
    if (capacity < required) return -ENOBUFS;
    if (pump_window(session) < 0) return -EAGAIN;
    GdkWindow *window = api.widget_get_window(session->window);
    if (!window) return -EIO;
    GdkPixbuf *capture = api.pixbuf_get_from_window(window, 0, 0,
        (int)(session->width / session->device_scale),
        (int)(session->height / session->device_scale));
    if (!capture) return -EIO;
    const int width = api.pixbuf_get_width(capture);
    const int height = api.pixbuf_get_height(capture);
    const int channels = api.pixbuf_get_n_channels(capture);
    const int stride = api.pixbuf_get_rowstride(capture);
    unsigned char *pixels = api.pixbuf_get_pixels(capture);
    if (width != (int)session->width || height != (int)session->height
        || (channels != 3 && channels != 4) || stride < width * channels || !pixels) {
        api.object_unref(capture);
        return -EIO;
    }
    // The returned GDK pixels are already at the physical surface scale.
    for (uint32_t y = 0; y < session->height; ++y) {
        for (uint32_t x = 0; x < session->width; ++x) {
            const unsigned char *source = pixels + (size_t)y * (size_t)stride
                + (size_t)x * channels;
            unsigned char *destination = output + ((size_t)y * session->width + x) * 4u;
            destination[0] = source[0];
            destination[1] = source[1];
            destination[2] = source[2];
            destination[3] = channels == 4 ? source[3] : 255;
        }
    }
    api.object_unref(capture);
    return (int64_t)required;
}

static GtkClipboard *clipboard(void)
{
    return api.clipboard_get(api.atom_intern_static_string("CLIPBOARD"));
}

static int64_t set_clipboard(WindowSession *session, const uint8_t *input, size_t count)
{
    if (!session->window) return -EBADF;
    if (count < 3) return -EINVAL;
    const uint16_t length = get_u16(input + 1);
    if (count != 3u + length || memchr(input + 3, 0, length)
        || !api.utf8_validate((const char *)input + 3, length, NULL)) return -EINVAL;
    GtkClipboard *board = clipboard();
    if (!board) return -ENODEV;
    api.clipboard_set_text(board, (const char *)input + 3, length);
    return 0;
}

static int64_t get_clipboard(WindowSession *session, uint8_t *output, size_t capacity)
{
    if (!session->window) return -EBADF;
    GtkClipboard *board = clipboard();
    if (!board) return -ENODEV;
    char *content = api.clipboard_wait_for_text(board);
    if (!content) return 0;
    const size_t length = strlen(content);
    if (length > 65535 || length > capacity) {
        api.glib_free(content);
        return -ENOBUFS;
    }
    memcpy(output, content, length);
    api.glib_free(content);
    return (int64_t)length;
}

static int64_t window_action(WindowSession *session, const uint8_t *input, size_t count)
{
    if (!session->window || session->destroyed) return -EBADF;
    const uint8_t action = input[0];
    if (action == WINDOW_MINIMIZE && count == 1) {
        api.window_iconify(session->window);
        return 0;
    }
    if (action == WINDOW_MAXIMIZE && count == 1) {
        api.window_maximize(session->window);
        return 0;
    }
    if (action == WINDOW_RESTORE && count == 1) {
        api.window_unmaximize(session->window);
        api.window_deiconify(session->window);
        return 0;
    }
    if (!session->press_ready || session->press_button > 5) return -EINVAL;
    if (action == WINDOW_BEGIN_MOVE && count == 1) {
        api.window_begin_move_drag(session->window, (int)session->press_button,
            session->press_root_x, session->press_root_y, session->press_time);
        session->press_ready = 0;
        return 0;
    }
    if (action == WINDOW_BEGIN_RESIZE && count == 2 && input[1] < 8) {
        api.window_begin_resize_drag(session->window, input[1],
            (int)session->press_button, session->press_root_x, session->press_root_y,
            session->press_time);
        session->press_ready = 0;
        return 0;
    }
    return -EINVAL;
}

static int64_t close_window(WindowSession *session)
{
    if (!session->window) return 0;
#if defined(__GLIBC__)
    const int had_gpu = session->gpu.area != NULL || session->last_gpu_presentation != 0;
#endif
    release_gpu(session);
    destroy_window_widgets(session);
    if (session->cpu.surface) api.surface_destroy(session->cpu.surface);
    GdkDisplay *display = api.display_get_default();
    if (display) api.display_flush(display);
    WindowSession **link = &windows;
    while (*link != session) link = &(*link)->next;
    *link = session->next;
    if (legacy_window == session) legacy_window = NULL;
    if (selected_window == session) selected_window = NULL;
    free(session);
#if defined(__GLIBC__)
    // Mesa may leave sizeable unused heap pages after destroying a GL context.
    if (had_gpu) malloc_trim(0);
#endif
    return 0;
}

static int64_t set_ime_cursor(WindowSession *session, const uint8_t *input, size_t count)
{
    if (!session->window || session->destroyed) return -EBADF;
    if (count != 9) return -EINVAL;
    const uint32_t left = get_u16(input + 1);
    const uint32_t top = get_u16(input + 3);
    const uint32_t right = left + get_u16(input + 5);
    const uint32_t bottom = top + get_u16(input + 7);
    if (right > session->width || bottom > session->height) return -EINVAL;
    const uint32_t scale = session->device_scale;
    const int x = (int)(left / scale);
    const int y = (int)(top / scale);
    const WindowRectangle area = {
        x, y,
        right > left ? (int)((right + scale - 1) / scale) - x : 0,
        bottom > top ? (int)((bottom + scale - 1) / scale) - y : 0
    };
    const int visible = area.width > 0 && area.height > 0;
    if (!session->caret_driven_ime || !visible) {
        /* Leaving the raw context or changing fields must not commit an
           unfinished composition into the next control. */
        session->resetting_ime = 1;
        set_ime_focus(session, 0);
        session->resetting_ime = 0;
    }
    session->caret_driven_ime = 1;
    session->caret_visible = visible;
    api.im_set_cursor_location(session->im, &area);
    set_ime_focus(session, session->focused && visible);
    return 0;
}

int64_t aila_bytes_v1(const uint8_t *input, size_t count,
    uint8_t *output, size_t capacity)
{
    if (!input || count < 1) return -EINVAL;
    if (initialized && !pthread_equal(owner_thread, pthread_self())) return -EPERM;
    // The following operation consumes the selection on the GTK owner thread.
    // Existing raw clients keep their window from the legacy open packet.
    WindowSession *session = selected_window ? selected_window : legacy_window;
    selected_window = NULL;
    if (input[0] == WINDOW_SELECT) {
        if (count != 5) return -EINVAL;
        selected_window = window_by_id(get_u32(input + 1));
        return selected_window ? 0 : -EBADF;
    }
    if (input[0] == WINDOW_OPEN || input[0] == WINDOW_OPEN_SESSION)
        return open_window(input, count, output, capacity);
    if (!session) return input[0] == WINDOW_CLOSE && count == 1 ? 0 : -EBADF;
    if (session->destroyed && input[0] != WINDOW_CLOSE
        && input[0] != WINDOW_NEXT && input[0] != WINDOW_WAIT_EVENT) return -EBADF;
    if (input[0] == WINDOW_HIDE && count == 1) {
        api.widget_hide(session->window);
        return 0;
    }
    if (input[0] == WINDOW_SHOW && count == 1) {
        api.window_deiconify(session->window);
        api.widget_show(session->window);
        api.window_present(session->window);
        return 0;
    }
    if (input[0] == WINDOW_SYSTEM_FRAME && count == 2) {
        if (input[1] > 1) return -EINVAL;
        if (session->decorated != input[1]) {
            session->decorated = input[1];
            api.window_set_decorated(session->window, session->decorated);
            announce_window_frame(session, api.widget_get_window(session->window));
        }
        if (capacity < WINDOW_OPEN_SURFACE_REPLY) return 0;
        const WindowScale scale = window_scale(session->scale_top * session->device_scale, session->scale_bottom);
        return report_surface(session, scale, output, capacity);
    }
    if (input[0] == WINDOW_PRESENT || input[0] == WINDOW_PRESENT_TRACKED_CPU)
        return present_window(session, input, count, input[0] == WINDOW_PRESENT_TRACKED_CPU);
    if (input[0] == WINDOW_PRESENT_CPU_PATCH) return present_cpu_patch(session, input, count);
    if (input[0] == WINDOW_PRESENT_CPU_SCROLL) return present_cpu_scroll(session, input, count);
    if (input[0] == WINDOW_GPU_ENABLE && count == 1) return enable_gpu(session);
    if (input[0] == WINDOW_PRESENT_GPU) return present_gpu(session, input + 1, count - 1, 0, NULL);
    if (input[0] == WINDOW_PRESENT_TRACKED_GPU) {
        if (count < 17 || !get_u64(input + 1)) return -EINVAL;
        return present_gpu(session, input + 17, count - 17, get_u64(input + 1), input + 9);
    }
    if (input[0] == WINDOW_PUMP && count == 1) return pump_window(session);
    if (input[0] == WINDOW_CAPTURE && count == 1) return capture_window(session, output, capacity);
    if (input[0] == WINDOW_CLOSE && count == 1) return close_window(session);
    if (input[0] == WINDOW_NEXT && count == 1) return wait_event(session, output, capacity, -1);
    if (input[0] == WINDOW_WAIT_EVENT && count == 5) {
        const uint32_t timeout = get_u32(input + 1);
        if (timeout > WINDOW_MAX_WAIT) return -EINVAL;
        return wait_event(session, output, capacity, (int)timeout);
    }
    if (input[0] == WINDOW_REQUEST_CLOSE && count == 1) {
        if (!session->window) return -EBADF;
        api.window_close(session->window);
        return 0;
    }
    if (input[0] == WINDOW_CLIPBOARD_SET) return set_clipboard(session, input, count);
    if (input[0] == WINDOW_CLIPBOARD_GET && count == 1)
        return get_clipboard(session, output, capacity);
    if (input[0] >= WINDOW_MINIMIZE && input[0] <= WINDOW_BEGIN_RESIZE)
        return window_action(session, input, count);
    if (input[0] == WINDOW_STATE && count == 1) {
        if (!session->window) return -EBADF;
        if (capacity < 2) return -ENOBUFS;
        GdkWindow *window = api.widget_get_window(session->window);
        if (!window) return -EIO;
        const int flags = api.window_get_state(window);
        output[0] = !!(flags & (1 << 1));
        output[1] = !!(flags & (1 << 2));
        return 2;
    }
    if (input[0] == WINDOW_START_TIMER && count == 5) {
        if (!session->window || session->destroyed) return -EBADF;
        if (capacity < 4) return -EINVAL;
        session->timers.last_id = last_timer_id;
        const int64_t id = gui_timer_start(&session->timers, get_u32(input + 1), api.timeout_add, emit_timer, session);
        last_timer_id = session->timers.last_id;
        if (id < 0) return id;
        put_u32(output, (uint32_t)id);
        return 4;
    }
    if (input[0] == WINDOW_CANCEL_TIMER && count == 5) {
        if (!session->window) return -EBADF;
        return gui_timer_cancel(&session->timers, get_u32(input + 1), api.source_remove);
    }
    if (input[0] == WINDOW_RESET_IME && count == 1) {
        if (!session->window || session->destroyed) return -EBADF;
        session->resetting_ime = 1;
        api.im_reset(session->im);
        session->resetting_ime = 0;
        return 0;
    }
    if (input[0] == WINDOW_IME_CURSOR) return set_ime_cursor(session, input, count);
    return -EINVAL;
}
