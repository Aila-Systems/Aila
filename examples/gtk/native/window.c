#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

typedef struct GtkWidget Widget;
typedef void (*SignalHandler)(void);
typedef void (*SignalCleanup)(void *, void *);

struct Gtk {
    int (*init_check)(int *, char ***);
    int (*utf8_validate)(const char *, long, const char **);
    Widget *(*window_new)(int);
    void (*set_title)(Widget *, const char *);
    void (*set_default_size)(Widget *, int, int);
    Widget *(*box_new)(int, int);
    Widget *(*label_new)(const char *);
    Widget *(*button_new)(const char *);
    void (*container_add)(Widget *, Widget *);
    void *(*ref_sink)(void *);
    void (*unref)(void *);
    unsigned long (*connect)(void *, const char *, SignalHandler, void *, SignalCleanup, unsigned);
    void (*destroy)(Widget *);
    void (*show_all)(Widget *);
    void (*grab_focus)(Widget *);
    int (*iterate)(int);
};

static bool load_gtk(void *library, struct Gtk *api)
{
#define LOAD(field, symbol) do { \
    api->field = dlsym(library, symbol); \
    if (api->field == NULL) return false; \
} while (0)
    LOAD(init_check, "gtk_init_check");
    LOAD(utf8_validate, "g_utf8_validate");
    LOAD(window_new, "gtk_window_new");
    LOAD(set_title, "gtk_window_set_title");
    LOAD(set_default_size, "gtk_window_set_default_size");
    LOAD(box_new, "gtk_box_new");
    LOAD(label_new, "gtk_label_new");
    LOAD(button_new, "gtk_button_new_with_label");
    LOAD(container_add, "gtk_container_add");
    LOAD(ref_sink, "g_object_ref_sink");
    LOAD(unref, "g_object_unref");
    LOAD(connect, "g_signal_connect_data");
    LOAD(destroy, "gtk_widget_destroy");
    LOAD(show_all, "gtk_widget_show_all");
    LOAD(grab_focus, "gtk_widget_grab_focus");
    LOAD(iterate, "gtk_main_iteration_do");
#undef LOAD
    return true;
}

struct Window {
    const struct Gtk *api;
    Widget *widget;
    bool closed;
};

static void button_clicked(Widget *button, void *data)
{
    (void)button;
    struct Window *window = data;
    window->api->destroy(window->widget);
}

static void window_destroyed(Widget *widget, void *data)
{
    (void)widget;
    struct Window *window = data;
    window->closed = true;
}

static int show_window(const struct Gtk *api, int width, int height,
                       const char *title, const char *label_text, const char *button_text)
{
    Widget *widget = api->window_new(0); // GTK_WINDOW_TOPLEVEL
    if (widget == NULL) return -ENOMEM;
    api->ref_sink(widget);
    struct Window window = {api, widget, false};

    int status = -ENOMEM;
    api->set_title(widget, title);
    api->set_default_size(widget, width, height);
    Widget *box = api->box_new(1, 12); // GTK_ORIENTATION_VERTICAL
    if (box == NULL) goto cleanup;
    api->container_add(widget, box);
    Widget *label = api->label_new(label_text);
    if (label == NULL) goto cleanup;
    api->container_add(box, label);
    Widget *button = api->button_new(button_text);
    if (button == NULL) goto cleanup;
    api->container_add(box, button);

    status = -EIO;
    if (api->connect(widget, "destroy", (SignalHandler)window_destroyed, &window, NULL, 0) == 0
        || api->connect(button, "clicked", (SignalHandler)button_clicked, &window, NULL, 0) == 0)
        goto cleanup;

    api->show_all(widget);
    api->grab_focus(button);
    while (!window.closed) api->iterate(1);
    status = 0;

cleanup:
    if (!window.closed) api->destroy(widget);
    api->unref(widget);
    return status;
}

static const char *take_string(const uint8_t **cursor, const uint8_t *end)
{
    const uint8_t *start = *cursor;
    const uint8_t *stop = memchr(start, 0, (size_t)(end - start));
    if (stop == NULL) return NULL;
    *cursor = stop + 1;
    return (const char *)start;
}

int64_t ailang_bytes_v1(const uint8_t *input, size_t size, uint8_t *output, size_t capacity)
{
    // Two little-endian uint16 dimensions and three NUL-terminated strings.
    if (size < 7) return -EINVAL;
    const int width = input[0] + 256 * input[1];
    const int height = input[2] + 256 * input[3];
    if (width == 0 || height == 0) return -EINVAL;

    const uint8_t *cursor = input + 4;
    const uint8_t *end = input + size;
    const char *title = take_string(&cursor, end);
    const char *label = take_string(&cursor, end);
    const char *button = take_string(&cursor, end);
    if (title == NULL || label == NULL || button == NULL || cursor != end) return -EINVAL;
    if (capacity < 1) return -ENOSPC;

    // GTK and GLib register process-global types. Release this reference after
    // the call while keeping the registered implementation mapped.
    void *library = dlopen("libgtk-3.so.0", RTLD_NOW | RTLD_LOCAL | RTLD_NODELETE);
    if (library == NULL) return -ENOENT;
    struct Gtk api;
    int status = -ENOSYS;
    if (load_gtk(library, &api)) {
        if (!api.utf8_validate(title, -1, NULL) || !api.utf8_validate(label, -1, NULL)
            || !api.utf8_validate(button, -1, NULL)) {
            status = -EINVAL;
        } else if (!api.init_check(NULL, NULL)) {
            status = -ENODEV;
        } else {
            status = show_window(&api, width, height, title, label, button);
        }
    }
    dlclose(library);
    if (status < 0) return status;
    output[0] = 1;
    return 1;
}
