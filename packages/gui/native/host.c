#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <pthread.h>

typedef struct CairoSurface CairoSurface;
typedef struct CairoContext CairoContext;
typedef struct PangoLayout PangoLayout;
typedef struct PangoFontDescription PangoFontDescription;
typedef struct GtkWidget GtkWidget;
typedef struct GdkEvent GdkEvent;
typedef struct GdkWindow GdkWindow;
typedef struct GtkIMContext GtkIMContext;
typedef struct PangoAttrList PangoAttrList;
typedef struct GtkClipboard GtkClipboard;

enum { GUI_OPEN = 1, GUI_PRESENT = 2, GUI_NEXT = 3, GUI_CLOSE = 4, GUI_PNG = 5,
    GUI_MEASURE_TEXT = 6, GUI_START_TIMER = 7, GUI_CANCEL_TIMER = 8,
    GUI_CLIPBOARD_SET = 9, GUI_CLIPBOARD_GET = 10 };
enum { EVENT_OPENED = 1, EVENT_RESIZED = 2, EVENT_POINTER_MOVE = 3, EVENT_POINTER_DOWN = 4,
    EVENT_POINTER_UP = 5, EVENT_KEY_DOWN = 6, EVENT_KEY_UP = 7,
    EVENT_TEXT_COMMITTED = 8, EVENT_CLOSE_REQUESTED = 9, EVENT_CLOSED = 10,
    EVENT_COMPOSITION_CHANGED = 11, EVENT_COMPOSITION_ENDED = 12,
    EVENT_FOCUS_ENTERED = 13, EVENT_FOCUS_LEFT = 14, EVENT_TIMER_FIRED = 15 };
enum { POINTER_EVENTS = 1 << 2 | 1 << 8 | 1 << 9,
    KEY_EVENTS = 1 << 10 | 1 << 11, FOCUS_EVENTS = 1 << 14 };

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
    void (*scale)(CairoContext *, double, double);
    PangoLayout *(*pango_create_layout)(CairoContext *);
    void (*pango_show_layout)(CairoContext *, PangoLayout *);
    void (*pango_set_text)(PangoLayout *, const char *, int);
    void (*pango_set_font)(PangoLayout *, const PangoFontDescription *);
    void (*pango_get_pixel_size)(PangoLayout *, int *, int *);
    void (*pango_attr_unref)(PangoAttrList *);
    PangoFontDescription *(*pango_font_from_string)(const char *);
    void (*pango_font_free)(PangoFontDescription *);
    void (*object_unref)(void *);
} api;

static int loaded;

static struct {
    int (*init_check)(int *, char ***);
    GtkWidget *(*window_new)(int);
    void (*window_set_default_size)(GtkWidget *, int, int);
    void (*window_set_title)(GtkWidget *, const char *);
    GtkWidget *(*drawing_area_new)(void);
    void (*container_add)(GtkWidget *, GtkWidget *);
    void (*widget_set_can_focus)(GtkWidget *, int);
    void (*widget_add_events)(GtkWidget *, int);
    void (*widget_show_all)(GtkWidget *);
    void (*widget_grab_focus)(GtkWidget *);
    void (*widget_queue_draw)(GtkWidget *);
    void (*widget_destroy)(GtkWidget *);
    GdkWindow *(*widget_get_window)(GtkWidget *);
    int (*widget_get_allocated_width)(GtkWidget *);
    int (*widget_get_allocated_height)(GtkWidget *);
    int (*main_iteration_do)(int);
    GtkIMContext *(*im_multicontext_new)(void);
    void (*im_set_client_window)(GtkIMContext *, GdkWindow *);
    int (*im_filter_keypress)(GtkIMContext *, GdkEvent *);
    void (*im_focus_in)(GtkIMContext *);
    void (*im_focus_out)(GtkIMContext *);
    void (*im_get_preedit)(GtkIMContext *, char **, PangoAttrList **, int *);
    GtkClipboard *(*clipboard_get)(void *);
    void (*clipboard_set_text)(GtkClipboard *, const char *, int);
    char *(*clipboard_wait_for_text)(GtkClipboard *);
    void *(*atom_intern_static_string)(const char *);
    unsigned long (*signal_connect_data)(void *, const char *, void (*)(void), void *, void *, int);
    void *(*object_ref_sink)(void *);
    int (*event_get_coords)(const GdkEvent *, double *, double *);
    int (*event_get_button)(const GdkEvent *, unsigned *);
    int (*event_get_keyval)(const GdkEvent *, unsigned *);
    int (*event_get_state)(const GdkEvent *, unsigned *);
    const char *(*keyval_name)(unsigned);
    int (*utf8_validate)(const char *, long, const char **);
    void (*free)(void *);
    unsigned (*timeout_add)(unsigned, int (*)(void *), void *);
    int (*source_remove)(unsigned);
} gtk;

static int gtk_loaded;
static int gtk_initialized;
static pthread_t gtk_thread;

static int load_gtk_api(void)
{
    if (gtk_loaded) return 1;
    void *gtk_library = dlopen("libgtk-3.so.0", RTLD_NOW | RTLD_LOCAL | RTLD_NODELETE);
    void *gdk_library = dlopen("libgdk-3.so.0", RTLD_NOW | RTLD_LOCAL | RTLD_NODELETE);
    void *glib_library = dlopen("libglib-2.0.so.0", RTLD_NOW | RTLD_LOCAL | RTLD_NODELETE);
    void *gobject_library = dlopen("libgobject-2.0.so.0", RTLD_NOW | RTLD_LOCAL | RTLD_NODELETE);
    if (!gtk_library || !gdk_library || !glib_library || !gobject_library) return 0;
#define LOAD_GTK(field, library, symbol) do { \
    gtk.field = dlsym(library, symbol); \
    if (!gtk.field) return 0; \
} while (0)
    LOAD_GTK(init_check, gtk_library, "gtk_init_check");
    LOAD_GTK(window_new, gtk_library, "gtk_window_new");
    LOAD_GTK(window_set_default_size, gtk_library, "gtk_window_set_default_size");
    LOAD_GTK(window_set_title, gtk_library, "gtk_window_set_title");
    LOAD_GTK(drawing_area_new, gtk_library, "gtk_drawing_area_new");
    LOAD_GTK(container_add, gtk_library, "gtk_container_add");
    LOAD_GTK(widget_set_can_focus, gtk_library, "gtk_widget_set_can_focus");
    LOAD_GTK(widget_add_events, gtk_library, "gtk_widget_add_events");
    LOAD_GTK(widget_show_all, gtk_library, "gtk_widget_show_all");
    LOAD_GTK(widget_grab_focus, gtk_library, "gtk_widget_grab_focus");
    LOAD_GTK(widget_queue_draw, gtk_library, "gtk_widget_queue_draw");
    LOAD_GTK(widget_destroy, gtk_library, "gtk_widget_destroy");
    LOAD_GTK(widget_get_window, gtk_library, "gtk_widget_get_window");
    LOAD_GTK(widget_get_allocated_width, gtk_library, "gtk_widget_get_allocated_width");
    LOAD_GTK(widget_get_allocated_height, gtk_library, "gtk_widget_get_allocated_height");
    LOAD_GTK(main_iteration_do, gtk_library, "gtk_main_iteration_do");
    LOAD_GTK(im_multicontext_new, gtk_library, "gtk_im_multicontext_new");
    LOAD_GTK(im_set_client_window, gtk_library, "gtk_im_context_set_client_window");
    LOAD_GTK(im_filter_keypress, gtk_library, "gtk_im_context_filter_keypress");
    LOAD_GTK(im_focus_in, gtk_library, "gtk_im_context_focus_in");
    LOAD_GTK(im_focus_out, gtk_library, "gtk_im_context_focus_out");
    LOAD_GTK(im_get_preedit, gtk_library, "gtk_im_context_get_preedit_string");
    LOAD_GTK(clipboard_get, gtk_library, "gtk_clipboard_get");
    LOAD_GTK(clipboard_set_text, gtk_library, "gtk_clipboard_set_text");
    LOAD_GTK(clipboard_wait_for_text, gtk_library, "gtk_clipboard_wait_for_text");
    LOAD_GTK(atom_intern_static_string, gdk_library, "gdk_atom_intern_static_string");
    LOAD_GTK(signal_connect_data, gobject_library, "g_signal_connect_data");
    LOAD_GTK(object_ref_sink, gobject_library, "g_object_ref_sink");
    LOAD_GTK(event_get_coords, gdk_library, "gdk_event_get_coords");
    LOAD_GTK(event_get_button, gdk_library, "gdk_event_get_button");
    LOAD_GTK(event_get_keyval, gdk_library, "gdk_event_get_keyval");
    LOAD_GTK(event_get_state, gdk_library, "gdk_event_get_state");
    LOAD_GTK(keyval_name, gdk_library, "gdk_keyval_name");
    LOAD_GTK(utf8_validate, glib_library, "g_utf8_validate");
    LOAD_GTK(free, glib_library, "g_free");
    LOAD_GTK(timeout_add, glib_library, "g_timeout_add");
    LOAD_GTK(source_remove, glib_library, "g_source_remove");
#undef LOAD_GTK
    gtk_loaded = 1;
    return 1;
}

static int load_render_api(void)
{
    if (loaded) return 1;
    void *cairo = dlopen("libcairo.so.2", RTLD_NOW | RTLD_LOCAL | RTLD_NODELETE);
    void *pango = dlopen("libpangocairo-1.0.so.0", RTLD_NOW | RTLD_LOCAL | RTLD_NODELETE);
    void *pango_core = dlopen("libpango-1.0.so.0", RTLD_NOW | RTLD_LOCAL | RTLD_NODELETE);
    void *gobject = dlopen("libgobject-2.0.so.0", RTLD_NOW | RTLD_LOCAL | RTLD_NODELETE);
    if (!cairo || !pango || !pango_core || !gobject) return 0;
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
    LOAD(scale, cairo, "cairo_scale");
    LOAD(pango_create_layout, pango, "pango_cairo_create_layout");
    LOAD(pango_show_layout, pango, "pango_cairo_show_layout");
    LOAD(pango_set_text, pango, "pango_layout_set_text");
    LOAD(pango_set_font, pango, "pango_layout_set_font_description");
    LOAD(pango_get_pixel_size, pango_core, "pango_layout_get_pixel_size");
    LOAD(pango_attr_unref, pango_core, "pango_attr_list_unref");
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

typedef struct {
    uint8_t kind;
    uint64_t at_millis;
    uint32_t window_id;
    int32_t x, y;
    uint32_t width, height;
    uint32_t detail, modifiers;
    char key[64];
    char text[4096];
} WindowEvent;

typedef struct {
    uint32_t id, source_id;
} WindowTimer;

static struct {
    GtkWidget *window;
    GtkWidget *area;
    GtkIMContext *im;
    uint16_t scale_top, scale_bottom;
    uint32_t id;
    uint8_t *display;
    size_t display_size;
    WindowEvent events[64];
    WindowTimer timers[64];
    unsigned head, length;
    int overflow, destroyed, paint_error;
} session;

static uint32_t next_window_id;
static uint32_t next_timer_id;

static uint64_t now_millis(void)
{
    struct timespec time;
    if (clock_gettime(CLOCK_MONOTONIC, &time) != 0) return 0;
    return (uint64_t)time.tv_sec * 1000 + (uint64_t)time.tv_nsec / 1000000;
}

static void queue_event(WindowEvent event)
{
    event.at_millis = now_millis();
    event.window_id = session.id;
    if (session.length == 64) {
        if (event.kind != EVENT_POINTER_MOVE) session.overflow = 1;
        return;
    }
    session.events[(session.head + session.length) % 64] = event;
    ++session.length;
}

static int on_draw(GtkWidget *area, CairoContext *context, void *data)
{
    (void)area;
    (void)data;
    if (session.display) {
        double scale = (double)session.scale_top / session.scale_bottom;
        api.scale(context, scale, scale);
        const uint8_t *cursor = session.display + 1;
        const uint8_t *end = session.display + session.display_size;
        uint16_t commands;
        if (!read_u16(&cursor, end, &commands)) session.paint_error = -EINVAL;
        else session.paint_error = paint(context, &cursor, end, commands);
    }
    return 0;
}

static void on_resize(GtkWidget *area, void *allocation, void *data)
{
    (void)allocation;
    (void)data;
    if (session.destroyed) return;
    WindowEvent event = { .kind = EVENT_RESIZED };
    event.width = ((uint32_t)gtk.widget_get_allocated_width(area) * session.scale_bottom
        + session.scale_top - 1) / session.scale_top;
    event.height = ((uint32_t)gtk.widget_get_allocated_height(area) * session.scale_bottom
        + session.scale_top - 1) / session.scale_top;
    queue_event(event);
}

static int on_delete(GtkWidget *window, GdkEvent *event, void *data)
{
    (void)window;
    (void)event;
    (void)data;
    queue_event((WindowEvent){ .kind = EVENT_CLOSE_REQUESTED });
    return 1;
}

static void on_destroy(GtkWidget *window, void *data)
{
    (void)window;
    (void)data;
    session.destroyed = 1;
    queue_event((WindowEvent){ .kind = EVENT_CLOSED });
}

static int on_key(GtkWidget *area, GdkEvent *input, void *data)
{
    (void)area;
    const uint8_t kind = (uint8_t)(uintptr_t)data;
    unsigned keyval = 0, modifiers = 0;
    if (!gtk.event_get_keyval(input, &keyval)) return 0;
    gtk.event_get_state(input, &modifiers);
    WindowEvent event = { .kind = kind, .detail = keyval, .modifiers = modifiers };
    const char *name = gtk.keyval_name(keyval);
    if (name) {
        const size_t length = strlen(name);
        if (length < sizeof(event.key)) memcpy(event.key, name, length + 1);
    }
    if (!event.key[0]) snprintf(event.key, sizeof(event.key), "Key_0x%08x", keyval);
    queue_event(event);
    return session.im ? gtk.im_filter_keypress(session.im, input) : 0;
}

static void on_commit(GtkIMContext *im, const char *content, void *data)
{
    (void)im;
    (void)data;
    if (!content || !*content) return;
    size_t length = strlen(content);
    if (length >= sizeof(((WindowEvent *)0)->text)) { session.overflow = 1; return; }
    WindowEvent event = { .kind = EVENT_TEXT_COMMITTED };
    memcpy(event.text, content, length + 1);
    queue_event(event);
}

static void on_preedit_changed(GtkIMContext *im, void *data)
{
    (void)data;
    char *content = NULL;
    PangoAttrList *attributes = NULL;
    int cursor = 0;
    gtk.im_get_preedit(im, &content, &attributes, &cursor);
    if (content && *content) {
        size_t length = strlen(content);
        if (length >= sizeof(((WindowEvent *)0)->text)) session.overflow = 1;
        else {
            WindowEvent event = { .kind = EVENT_COMPOSITION_CHANGED };
            memcpy(event.text, content, length + 1);
            queue_event(event);
        }
    }
    if (attributes) api.pango_attr_unref(attributes);
    if (content) gtk.free(content);
}

static void on_preedit_end(GtkIMContext *im, void *data)
{
    (void)im;
    (void)data;
    queue_event((WindowEvent){ .kind = EVENT_COMPOSITION_ENDED });
}

static void on_realize(GtkWidget *area, void *data)
{
    (void)data;
    if (session.im) gtk.im_set_client_window(session.im, gtk.widget_get_window(area));
}

static int on_focus(GtkWidget *area, GdkEvent *event, void *data)
{
    (void)area;
    (void)event;
    uint8_t kind = (uint8_t)(uintptr_t)data;
    if (kind == EVENT_FOCUS_ENTERED) gtk.im_focus_in(session.im);
    else gtk.im_focus_out(session.im);
    queue_event((WindowEvent){ .kind = kind });
    return 0;
}

static int on_pointer(GtkWidget *area, GdkEvent *input, void *data)
{
    (void)area;
    WindowEvent event = { .kind = (uint8_t)(uintptr_t)data };
    double x = 0, y = 0;
    unsigned button = 0, modifiers = 0;
    if (!gtk.event_get_coords(input, &x, &y)) return 0;
    gtk.event_get_button(input, &button);
    gtk.event_get_state(input, &modifiers);
    event.x = (int32_t)(x * session.scale_bottom / session.scale_top);
    event.y = (int32_t)(y * session.scale_bottom / session.scale_top);
    event.detail = button;
    event.modifiers = modifiers;
    queue_event(event);
    return 0;
}

static int64_t open_window(const uint8_t *input, size_t count, uint8_t *output, size_t capacity)
{
    if (session.window) return -EBUSY;
    const uint8_t *cursor = input + 1;
    const uint8_t *end = input + count;
    uint32_t width, height;
    uint16_t scale_top, scale_bottom, title_length;
    if (!read_u32(&cursor, end, &width) || !read_u32(&cursor, end, &height)
        || !read_u16(&cursor, end, &scale_top) || !read_u16(&cursor, end, &scale_bottom)
        || !read_u16(&cursor, end, &title_length) || width < 1 || height < 1
        || width > 10000 || height > 10000 || title_length < 1 || title_length > 256
        || scale_top < 1 || scale_top > 1024 || scale_bottom < 1 || scale_bottom > 1024
        || ((uint64_t)width * scale_top + scale_bottom - 1) / scale_bottom > 10000
        || ((uint64_t)height * scale_top + scale_bottom - 1) / scale_bottom > 10000
        || end - cursor != title_length || capacity < 4) return -EINVAL;
    if (memchr(cursor, 0, title_length)) return -EINVAL;
    if (!load_render_api() || !load_gtk_api()) return -ENOSYS;
    if (!gtk.utf8_validate((const char *)cursor, title_length, NULL)) return -EINVAL;
    if (!gtk_initialized) {
        if (!gtk.init_check(NULL, NULL)) return -ENODEV;
        gtk_thread = pthread_self();
        gtk_initialized = 1;
    } else if (!pthread_equal(pthread_self(), gtk_thread)) return -EPERM;
    char title[257];
    memcpy(title, cursor, title_length);
    title[title_length] = 0;
    GtkIMContext *im = gtk.im_multicontext_new();
    if (!im) return -ENOMEM;
    GtkWidget *window = gtk.window_new(0);
    GtkWidget *area = gtk.drawing_area_new();
    if (!window || !area) {
        if (window) gtk.widget_destroy(window);
        if (area) gtk.widget_destroy(area);
        api.object_unref(im);
        return -ENOMEM;
    }
    gtk.object_ref_sink(window);
    memset(&session, 0, sizeof(session));
    session.window = window;
    session.area = area;
    session.im = im;
    session.scale_top = scale_top;
    session.scale_bottom = scale_bottom;
    session.id = ++next_window_id;
    gtk.window_set_title(window, title);
    gtk.window_set_default_size(window,
        (int)(((uint64_t)width * scale_top + scale_bottom - 1) / scale_bottom),
        (int)(((uint64_t)height * scale_top + scale_bottom - 1) / scale_bottom));
    gtk.widget_set_can_focus(area, 1);
    gtk.widget_add_events(area, POINTER_EVENTS | KEY_EVENTS | FOCUS_EVENTS);
    gtk.container_add(window, area);
#define CONNECT(instance, signal, callback, user) \
    gtk.signal_connect_data(instance, signal, (void (*)(void))callback, user, NULL, 0)
    CONNECT(window, "delete-event", on_delete, NULL);
    CONNECT(window, "destroy", on_destroy, NULL);
    CONNECT(area, "draw", on_draw, NULL);
    CONNECT(area, "size-allocate", on_resize, NULL);
    CONNECT(area, "realize", on_realize, NULL);
    CONNECT(area, "focus-in-event", on_focus, (void *)(uintptr_t)EVENT_FOCUS_ENTERED);
    CONNECT(area, "focus-out-event", on_focus, (void *)(uintptr_t)EVENT_FOCUS_LEFT);
    CONNECT(area, "key-press-event", on_key, (void *)(uintptr_t)EVENT_KEY_DOWN);
    CONNECT(area, "key-release-event", on_key, (void *)(uintptr_t)EVENT_KEY_UP);
    CONNECT(area, "motion-notify-event", on_pointer, (void *)(uintptr_t)EVENT_POINTER_MOVE);
    CONNECT(area, "button-press-event", on_pointer, (void *)(uintptr_t)EVENT_POINTER_DOWN);
    CONNECT(area, "button-release-event", on_pointer, (void *)(uintptr_t)EVENT_POINTER_UP);
    CONNECT(im, "commit", on_commit, NULL);
    CONNECT(im, "preedit-changed", on_preedit_changed, NULL);
    CONNECT(im, "preedit-end", on_preedit_end, NULL);
#undef CONNECT
    queue_event((WindowEvent){ .kind = EVENT_OPENED });
    gtk.widget_show_all(window);
    gtk.widget_grab_focus(area);
    output[0] = (uint8_t)session.id;
    output[1] = (uint8_t)(session.id >> 8);
    output[2] = (uint8_t)(session.id >> 16);
    output[3] = (uint8_t)(session.id >> 24);
    return 4;
}

static int64_t present_window(const uint8_t *input, size_t count)
{
    if (!session.window || session.destroyed) return -EBADF;
    if (count < 3 || count > 4194304) return -EINVAL;
    uint8_t *copy = malloc(count);
    if (!copy) return -ENOMEM;
    memcpy(copy, input, count);
    free(session.display);
    session.display = copy;
    session.display_size = count;
    session.paint_error = 0;
    gtk.widget_queue_draw(session.area);
    return 0;
}

static void write_u16(uint8_t **cursor, uint16_t value)
{
    *(*cursor)++ = (uint8_t)value;
    *(*cursor)++ = (uint8_t)(value >> 8);
}

static void write_u32(uint8_t **cursor, uint32_t value)
{
    write_u16(cursor, (uint16_t)value);
    write_u16(cursor, (uint16_t)(value >> 16));
}

static void write_u64(uint8_t **cursor, uint64_t value)
{
    write_u32(cursor, (uint32_t)value);
    write_u32(cursor, (uint32_t)(value >> 32));
}

static int64_t next_event(uint8_t *output, size_t capacity)
{
    if (!session.window) return -EBADF;
    while (!session.length && !session.overflow && !session.paint_error && !session.destroyed)
        gtk.main_iteration_do(1);
    if (session.paint_error) return session.paint_error;
    if (session.overflow) { session.overflow = 0; return -ENOBUFS; }
    if (!session.length) return -EBADF;
    const WindowEvent *event = &session.events[session.head];
    size_t key_length = strlen(event->key);
    size_t text_length = strlen(event->text);
    size_t length = 45 + key_length + text_length;
    if (capacity < length) return -ENOBUFS;
    uint8_t *cursor = output;
    *cursor++ = event->kind;
    write_u64(&cursor, event->at_millis);
    write_u32(&cursor, event->window_id);
    write_u32(&cursor, (uint32_t)event->x);
    write_u32(&cursor, (uint32_t)event->y);
    write_u32(&cursor, event->width);
    write_u32(&cursor, event->height);
    write_u16(&cursor, session.scale_top);
    write_u16(&cursor, session.scale_bottom);
    write_u32(&cursor, event->detail);
    write_u32(&cursor, event->modifiers);
    write_u16(&cursor, (uint16_t)key_length);
    write_u16(&cursor, (uint16_t)text_length);
    memcpy(cursor, event->key, key_length);
    memcpy(cursor + key_length, event->text, text_length);
    session.head = (session.head + 1) % 64;
    --session.length;
    return (int64_t)length;
}

static int timer_fired(void *data)
{
    WindowTimer *timer = data;
    if (timer->source_id) {
        uint32_t id = timer->id;
        timer->id = 0;
        timer->source_id = 0;
        queue_event((WindowEvent){ .kind = EVENT_TIMER_FIRED, .detail = id });
    }
    return 0;
}

static int64_t start_timer(const uint8_t *input, size_t count, uint8_t *output, size_t capacity)
{
    if (!session.window || session.destroyed) return -EBADF;
    const uint8_t *cursor = input + 1;
    const uint8_t *end = input + count;
    uint32_t delay;
    if (!read_u32(&cursor, end, &delay) || cursor != end || delay < 1
        || delay > 600000 || capacity < 4) return -EINVAL;
    for (size_t index = 0; index < 64; ++index) {
        WindowTimer *timer = &session.timers[index];
        if (timer->source_id) continue;
        timer->id = ++next_timer_id;
        timer->source_id = gtk.timeout_add(delay, timer_fired, timer);
        if (!timer->source_id) { timer->id = 0; return -ENOMEM; }
        uint8_t *out = output;
        write_u32(&out, timer->id);
        return 4;
    }
    return -ENOSPC;
}

static int64_t cancel_timer(const uint8_t *input, size_t count)
{
    if (!session.window) return -EBADF;
    const uint8_t *cursor = input + 1;
    const uint8_t *end = input + count;
    uint32_t id;
    if (!read_u32(&cursor, end, &id) || cursor != end || id == 0) return -EINVAL;
    for (size_t index = 0; index < 64; ++index) {
        WindowTimer *timer = &session.timers[index];
        if (timer->id != id || !timer->source_id) continue;
        gtk.source_remove(timer->source_id);
        timer->id = 0;
        timer->source_id = 0;
        return 0;
    }
    return -ENOENT;
}

static GtkClipboard *clipboard(void)
{
    return gtk.clipboard_get(gtk.atom_intern_static_string("CLIPBOARD"));
}

static int64_t set_clipboard(const uint8_t *input, size_t count)
{
    if (!session.window || session.destroyed) return -EBADF;
    const uint8_t *cursor = input + 1;
    const uint8_t *end = input + count;
    uint16_t length;
    if (!read_u16(&cursor, end, &length) || end - cursor != length
        || memchr(cursor, 0, length)
        || !gtk.utf8_validate((const char *)cursor, length, NULL)) return -EINVAL;
    GtkClipboard *board = clipboard();
    if (!board) return -ENODEV;
    gtk.clipboard_set_text(board, (const char *)cursor, length);
    return 0;
}

static int64_t get_clipboard(uint8_t *output, size_t capacity)
{
    if (!session.window || session.destroyed) return -EBADF;
    GtkClipboard *board = clipboard();
    if (!board) return -ENODEV;
    char *content = gtk.clipboard_wait_for_text(board);
    if (!content) return 0;
    size_t length = strlen(content);
    if (length > capacity) { gtk.free(content); return -ENOBUFS; }
    memcpy(output, content, length);
    gtk.free(content);
    return (int64_t)length;
}

static int64_t close_window(void)
{
    if (!session.window) return 0;
    for (size_t index = 0; index < 64; ++index)
        if (session.timers[index].source_id) gtk.source_remove(session.timers[index].source_id);
    GtkWidget *window = session.window;
    session.window = NULL;
    gtk.im_focus_out(session.im);
    gtk.im_set_client_window(session.im, NULL);
    if (!session.destroyed) gtk.widget_destroy(window);
    api.object_unref(window);
    api.object_unref(session.im);
    free(session.display);
    memset(&session, 0, sizeof(session));
    return 0;
}

static int64_t render_png(const uint8_t *input, size_t count)
{
    const uint8_t *cursor = input + 1;
    const uint8_t *end = input + count;
    uint32_t width, height;
    uint16_t scale_top, scale_bottom, path_length, commands;
    if (!read_u32(&cursor, end, &width) || !read_u32(&cursor, end, &height)
        || !read_u16(&cursor, end, &scale_top) || !read_u16(&cursor, end, &scale_bottom)
        || !read_u16(&cursor, end, &path_length) || !width || !height || width > 10000 || height > 10000
        || scale_top < 1 || scale_top > 1024 || scale_bottom < 1 || scale_bottom > 1024
        || !path_length || path_length > 4095 || end - cursor < path_length) return -EINVAL;
    uint64_t device_width = ((uint64_t)width * scale_top + scale_bottom - 1) / scale_bottom;
    uint64_t device_height = ((uint64_t)height * scale_top + scale_bottom - 1) / scale_bottom;
    if (!device_width || !device_height || device_width > 10000 || device_height > 10000
        || device_width * device_height > 16777216) return -EINVAL;
    if (memchr(cursor, 0, path_length)) return -EINVAL;
    char path[4096];
    memcpy(path, cursor, path_length);
    path[path_length] = 0;
    cursor += path_length;
    if (!read_u16(&cursor, end, &commands)) return -EINVAL;
    if (!load_render_api()) return -ENOSYS;
    CairoSurface *surface = api.image_surface_create(0, (int)device_width, (int)device_height);
    if (!surface) return -ENOMEM;
    int result = -ENOMEM;
    if (api.surface_status(surface) == 0) {
        CairoContext *context = api.create(surface);
        if (context) {
            double scale = (double)scale_top / scale_bottom;
            api.scale(context, scale, scale);
            result = paint(context, &cursor, end, commands);
            api.destroy(context);
            if (!result && api.surface_write_to_png(surface, path) != 0) result = -EIO;
        }
    }
    api.surface_destroy(surface);
    return result;
}

static int64_t measure_text(const uint8_t *input, size_t count, uint8_t *output, size_t capacity)
{
    const uint8_t *cursor = input + 1;
    const uint8_t *end = input + count;
    uint16_t font, text_length;
    if (!read_u16(&cursor, end, &font) || !read_u16(&cursor, end, &text_length)
        || font < 1 || font > 4096 || end - cursor != text_length || capacity < 8)
        return -EINVAL;
    if (!load_render_api()) return -ENOSYS;
    CairoSurface *surface = api.image_surface_create(0, 1, 1);
    if (!surface) return -ENOMEM;
    int64_t result = -ENOMEM;
    if (api.surface_status(surface) == 0) {
        CairoContext *context = api.create(surface);
        if (context) {
            char description[32];
            snprintf(description, sizeof(description), "Sans %u", font);
            PangoFontDescription *style = api.pango_font_from_string(description);
            PangoLayout *layout = api.pango_create_layout(context);
            if (style && layout) {
                api.pango_set_font(layout, style);
                api.pango_set_text(layout, (const char *)cursor, text_length);
                int width = 0, height = 0;
                api.pango_get_pixel_size(layout, &width, &height);
                if (width >= 0 && height >= 0) {
                    uint8_t *out = output;
                    write_u32(&out, (uint32_t)width);
                    write_u32(&out, (uint32_t)height);
                    result = 8;
                }
            }
            if (layout) api.object_unref(layout);
            if (style) api.pango_font_free(style);
            api.destroy(context);
        }
    }
    api.surface_destroy(surface);
    return result;
}

int64_t aila_bytes_v1(const uint8_t *input, size_t count, uint8_t *output, size_t capacity)
{
    if (!input || count < 1) return -EINVAL;
    if (gtk_initialized && !pthread_equal(pthread_self(), gtk_thread) && input[0] != GUI_PNG)
        return -EPERM;
    if (input[0] == GUI_OPEN) return open_window(input, count, output, capacity);
    if (input[0] == GUI_PRESENT) return present_window(input, count);
    if (input[0] == GUI_NEXT && count == 1) return next_event(output, capacity);
    if (input[0] == GUI_CLOSE && count == 1) return close_window();
    if (input[0] == GUI_PNG) return render_png(input, count);
    if (input[0] == GUI_MEASURE_TEXT) return measure_text(input, count, output, capacity);
    if (input[0] == GUI_START_TIMER) return start_timer(input, count, output, capacity);
    if (input[0] == GUI_CANCEL_TIMER) return cancel_timer(input, count);
    if (input[0] == GUI_CLIPBOARD_SET) return set_clipboard(input, count);
    if (input[0] == GUI_CLIPBOARD_GET && count == 1) return get_clipboard(output, capacity);
    return -EINVAL;
}
