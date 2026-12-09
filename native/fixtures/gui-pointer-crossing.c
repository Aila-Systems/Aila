#include <assert.h>
#include "../../packages/gui/native/pixel-window.c"

static int native_window;
static int other_window;
static int x11_backend = 1;

static GdkWindow *get_window(GtkWidget *widget)
{
    (void)widget;
    return (GdkWindow *)&native_window;
}

static unsigned long x11_window_type(void) { return 7; }

static int is_x11_window(void *native, unsigned long kind)
{
    return x11_backend && native == &native_window && kind == x11_window_type();
}

static int get_event_type(const GdkEvent *event)
{
    int type;
    memcpy(&type, event, sizeof(type));
    return type;
}

static int get_width(GtkWidget *widget) { (void)widget; return 680; }
static int get_height(GtkWidget *widget) { (void)widget; return 740; }

int main(void)
{
    api.widget_get_window = get_window;
    api.x11_window_get_type = x11_window_type;
    api.type_check_instance_is_a = is_x11_window;
    api.event_get_event_type = get_event_type;
    api.widget_get_allocated_width = get_width;
    api.widget_get_allocated_height = get_height;
    GdkCrossingEvent crossing = {
        .type = GDK_LEAVE_NOTIFY, .window = get_window(NULL), .x = 80, .y = 164,
        .mode = GDK_CROSSING_UNGRAB, .detail = GDK_NOTIFY_INFERIOR,
    };
    const GdkEvent *input = (const GdkEvent *)&crossing;
    assert(is_x11_ungrab_to_child(NULL, input));

    crossing.x = -1;
    assert(!is_x11_ungrab_to_child(NULL, input));
    crossing.x = get_width(NULL);
    assert(!is_x11_ungrab_to_child(NULL, input));
    crossing.x = 80;
    crossing.y = get_height(NULL);
    assert(!is_x11_ungrab_to_child(NULL, input));
    crossing.y = 164;
    crossing.mode = 0;
    assert(!is_x11_ungrab_to_child(NULL, input));
    crossing.mode = 1;
    assert(!is_x11_ungrab_to_child(NULL, input));
    crossing.mode = GDK_CROSSING_UNGRAB;
    crossing.detail = 1;
    assert(!is_x11_ungrab_to_child(NULL, input));
    crossing.detail = GDK_NOTIFY_INFERIOR;
    crossing.send_event = 1;
    assert(!is_x11_ungrab_to_child(NULL, input));
    crossing.send_event = 0;
    crossing.window = (GdkWindow *)&other_window;
    assert(!is_x11_ungrab_to_child(NULL, input));
    crossing.window = get_window(NULL);
    x11_backend = 0;
    assert(!is_x11_ungrab_to_child(NULL, input));
    x11_backend = 1;
    api.x11_window_get_type = NULL;
    assert(!is_x11_ungrab_to_child(NULL, input));
    puts("PASS GTK crossing keeps hover only for an X11 ungrab to a child");
}
