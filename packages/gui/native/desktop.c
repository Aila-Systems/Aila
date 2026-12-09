#include <errno.h>
#include <stddef.h>
#include <stdint.h>

#if defined(__linux__)
#include <pthread.h>
#include <string.h>

#include "desktop-gio.h"
#include "window-wire.h"

enum { DESKTOP_OPEN = 1, DESKTOP_TRAY, DESKTOP_NOTIFY, DESKTOP_POLL, DESKTOP_CLOSE };
enum { ACTION_TRAY = 1, ACTION_NOTIFICATION };
enum { DESKTOP_MENU_ITEMS = 16, DESKTOP_ACTIONS = 64, DESKTOP_NOTIFICATIONS = 32 };
enum { DBUS_SESSION = 2, DBUS_AUTHENTICATION_CLIENT = 1, DBUS_MESSAGE_BUS_CONNECTION = 8 };
enum { DBUS_DEFAULT_CALL_FLAGS = 0, DBUS_NO_AUTO_START = 1, DESKTOP_CALL_MILLIS = 1000 };

#define NOTIFY_SERVICE "org.freedesktop.Notifications"
#define NOTIFY_PATH "/org/freedesktop/Notifications"
#define WATCHER_PATH "/StatusNotifierWatcher"
#define TRAY_PATH "/StatusNotifierItem"
#define MENU_PATH "/MenuBar"
#define MENU_INTERFACE "com.canonical.dbusmenu"
#define ACTION_KEY "aila"

#define ARG(type) "<arg type='" type "' direction='in'/>"
#define OUT(type) "<arg type='" type "' direction='out'/>"
#define PROP(name, type) "<property name='" name "' type='" type "' access='read'/>"
#define TRAY_INTERFACE(name) \
    "<interface name='" name "'>" \
    PROP("Category", "s") PROP("Id", "s") PROP("Title", "s") PROP("Status", "s") \
    PROP("WindowId", "i") PROP("IconThemePath", "s") PROP("Menu", "o") PROP("ItemIsMenu", "b") \
    PROP("IconName", "s") PROP("IconPixmap", "a(iiay)") \
    PROP("OverlayIconName", "s") PROP("OverlayIconPixmap", "a(iiay)") \
    PROP("AttentionIconName", "s") PROP("AttentionIconPixmap", "a(iiay)") PROP("AttentionMovieName", "s") \
    PROP("ToolTip", "(sa(iiay)ss)") \
    "<method name='ContextMenu'>" ARG("i") ARG("i") "</method>" \
    "<method name='Activate'>" ARG("i") ARG("i") "</method>" \
    "<method name='SecondaryActivate'>" ARG("i") ARG("i") "</method>" \
    "<method name='Scroll'>" ARG("i") ARG("s") "</method>" \
    "</interface>"

static const char desktop_interfaces[] =
    "<node>"
    TRAY_INTERFACE("org.kde.StatusNotifierItem")
    TRAY_INTERFACE("org.freedesktop.StatusNotifierItem")
    "<interface name='" MENU_INTERFACE "'>"
    PROP("Version", "u") PROP("TextDirection", "s") PROP("Status", "s") PROP("IconThemePath", "as")
    "<method name='GetLayout'>" ARG("i") ARG("i") ARG("as") OUT("u") OUT("(ia{sv}av)") "</method>"
    "<method name='GetGroupProperties'>" ARG("ai") ARG("as") OUT("a(ia{sv})") "</method>"
    "<method name='GetProperty'>" ARG("i") ARG("s") OUT("v") "</method>"
    "<method name='Event'>" ARG("i") ARG("s") ARG("v") ARG("u") "</method>"
    "<method name='EventGroup'>" ARG("a(isvu)") OUT("ai") "</method>"
    "<method name='AboutToShow'>" ARG("i") OUT("b") "</method>"
    "<method name='AboutToShowGroup'>" ARG("ai") OUT("ai") OUT("ai") "</method>"
    "</interface></node>";
#undef TRAY_INTERFACE
#undef PROP
#undef OUT
#undef ARG

typedef struct { uint32_t command; char label[97]; } MenuItem;
typedef struct { unsigned kind; uint32_t command, notice; } Action;
typedef struct { uint32_t id, action; char sender[256]; } Notice;

static struct {
    GDBusConnection *bus;
    GDBusNodeInfo *interfaces;
    pthread_t owner;
    unsigned objects[3], subscription;
    char id[129], title[257], icon[129];
    uint32_t primary;
    unsigned menu_length;
    MenuItem menu[DESKTOP_MENU_ITEMS];
    Action actions[DESKTOP_ACTIONS];
    unsigned head, queued;
    int overflow;
    Notice notifications[DESKTOP_NOTIFICATIONS];
} desktop;
static pthread_mutex_t desktop_lock = PTHREAD_MUTEX_INITIALIZER;

typedef struct {
    const uint8_t *next;
    const uint8_t *end;
} DesktopRequest;

static int read_integer(DesktopRequest *request, uint32_t *value)
{
    if (request->end - request->next < 4) return 0;
    *value = get_u32(request->next);
    request->next += 4;
    return 1;
}

static int read_text(DesktopRequest *request, char *text, size_t capacity)
{
    if (request->end - request->next < 2) return 0;
    const size_t size = get_u16(request->next);
    request->next += 2;
    if (size >= capacity || (size_t)(request->end - request->next) < size
        || !gio.utf8_valid((const char *)request->next, (intptr_t)size, NULL)) return 0;
    memcpy(text, request->next, size);
    text[size] = '\0';
    request->next += size;
    return 1;
}

static void enqueue_action(unsigned kind, uint32_t command, uint32_t notice)
{
    if (!command) return;
    if (desktop.queued == DESKTOP_ACTIONS) {
        desktop.overflow = 1;
        return;
    }
    const unsigned index = (desktop.head + desktop.queued++) % DESKTOP_ACTIONS;
    desktop.actions[index] = (Action){kind, command, notice};
}

static GVariant *empty_array(const char *type)
{
    return gio.array((const GVariantType *)type, NULL, 0);
}

static int contains_string(GVariant *array, const char *value)
{
    const size_t count = gio.children(array);
    for (size_t index = 0; index < count; ++index) {
        const char *entry;
        gio.get_child(array, index, "&s", &entry);
        if (!strcmp(entry, value)) return 1;
    }
    return 0;
}

static GVariant *tray_property(GDBusConnection *bus, const char *sender, const char *path,
    const char *interface, const char *name, GError **error, void *data)
{
    (void)bus; (void)sender; (void)path; (void)interface; (void)error; (void)data;
    if (!strcmp(name, "Category")) return gio.variant("s", "ApplicationStatus");
    if (!strcmp(name, "Status")) return gio.variant("s", "Active");
    if (!strcmp(name, "Id")) return gio.variant("s", desktop.id);
    if (!strcmp(name, "Title")) return gio.variant("s", desktop.title);
    if (!strcmp(name, "IconName")) return gio.variant("s", desktop.icon);
    if (!strcmp(name, "WindowId")) return gio.variant("i", 0);
    if (!strcmp(name, "Menu")) return gio.variant("o", MENU_PATH);
    if (!strcmp(name, "ItemIsMenu")) return gio.variant("b", 0);
    if (!strcmp(name, "ToolTip")) {
        return gio.variant("(s@a(iiay)ss)", desktop.icon, empty_array("(iiay)"), desktop.title, "");
    }
    if (strstr(name, "Pixmap")) return empty_array("(iiay)");
    return gio.variant("s", "");
}

static void tray_method(GDBusConnection *bus, const char *sender, const char *path,
    const char *interface, const char *method, GVariant *args, GDBusMethodInvocation *call, void *data)
{
    (void)bus; (void)sender; (void)path; (void)interface; (void)args; (void)data;
    if (!strcmp(method, "Activate")) enqueue_action(ACTION_TRAY, desktop.primary, 0);
    gio.reply(call, NULL);
}

static GVariant *menu_property(GDBusConnection *bus, const char *sender, const char *path,
    const char *interface, const char *name, GError **error, void *data)
{
    (void)bus; (void)sender; (void)path; (void)interface; (void)error; (void)data;
    if (!strcmp(name, "Version")) return gio.variant("u", 3u);
    if (!strcmp(name, "TextDirection")) return gio.variant("s", "ltr");
    if (!strcmp(name, "Status")) return gio.variant("s", "normal");
    return empty_array("s");
}

static int valid_menu_id(int id)
{
    return id >= 0 && (unsigned)id <= desktop.menu_length;
}

static GVariant *menu_item_property(int id, const char *name)
{
    if (id == 0) {
        if (!strcmp(name, "children-display")) return gio.variant("s", "submenu");
        return NULL;
    }
    if (!strcmp(name, "label")) return gio.variant("s", desktop.menu[id - 1].label);
    if (!strcmp(name, "enabled") || !strcmp(name, "visible")) return gio.variant("b", 1);
    if (!strcmp(name, "type")) return gio.variant("s", "standard");
    return NULL;
}

static GVariant *menu_item_properties(int id, GVariant *names)
{
    static const char *const properties[] = {"children-display", "label", "enabled", "visible", "type"};
    GVariant *entries[sizeof(properties) / sizeof(*properties)];
    size_t count = 0;
    for (size_t index = 0; index < sizeof(properties) / sizeof(*properties); ++index) {
        if (!gio.children(names) || contains_string(names, properties[index])) {
            GVariant *value = menu_item_property(id, properties[index]);
            if (value) entries[count++] = gio.variant("{sv}", properties[index], value);
        }
    }
    return gio.array((const GVariantType *)"{sv}", entries, count);
}

static GVariant *menu_layout(int id, int depth, GVariant *names)
{
    GVariant *children[DESKTOP_MENU_ITEMS];
    unsigned count = 0;
    if (id == 0 && depth != 0) {
        for (unsigned index = 0; index < desktop.menu_length; ++index) {
            GVariant *child = gio.variant("(i@a{sv}@av)", (int)index + 1,
                menu_item_properties((int)index + 1, names), empty_array("v"));
            children[count++] = gio.box(child);
        }
    }
    return gio.variant("(i@a{sv}@av)", id, menu_item_properties(id, names),
        gio.array((const GVariantType *)"v", children, count));
}

static int menu_event(GVariant *args)
{
    int id;
    const char *event;
    gio.get_child(args, 0, "i", &id);
    gio.get_child(args, 1, "&s", &event);
    if (id <= 0 || !valid_menu_id(id)) return 0;
    if (!strcmp(event, "clicked")) enqueue_action(ACTION_TRAY, desktop.menu[id - 1].command, 0);
    return 1;
}

static void menu_group_event(GVariant *args, GDBusMethodInvocation *call)
{
    GVariant *events = gio.child(args, 0);
    const size_t count = gio.children(events);
    GVariant *invalid[DESKTOP_ACTIONS];
    size_t invalid_count = 0;
    if (count > DESKTOP_ACTIONS) {
        gio.reply_error(call, "org.freedesktop.DBus.Error.LimitsExceeded", "Too many menu events");
    } else {
        for (size_t index = 0; index < count; ++index) {
            GVariant *event = gio.child(events, index);
            if (!menu_event(event)) invalid[invalid_count++] = gio.child(event, 0);
            gio.unref(event);
        }
        GVariant *errors = gio.array((const GVariantType *)"i", invalid, invalid_count);
        gio.reply(call, gio.variant("(@ai)", errors));
        for (size_t index = 0; index < invalid_count; ++index) gio.unref(invalid[index]);
    }
    gio.unref(events);
}

static void menu_group_properties(GVariant *args, GDBusMethodInvocation *call)
{
    GVariant *ids, *names;
    gio.get(args, "(@ai@as)", &ids, &names);
    GVariant *entries[DESKTOP_MENU_ITEMS + 1];
    size_t count = 0;
    /* The menu has one root and at most sixteen leaves. A caller can request
       the same item more than once, which does not change its properties. */
    unsigned seen = 0;
    const size_t requests = gio.children(ids);
    for (size_t index = 0; index < requests; ++index) {
        int id;
        gio.get_child(ids, index, "i", &id);
        if (!valid_menu_id(id) || (seen & (1u << id))) continue;
        seen |= 1u << id;
        entries[count++] = gio.variant("(i@a{sv})", id, menu_item_properties(id, names));
    }
    if (!requests) {
        for (unsigned id = 0; id <= desktop.menu_length; ++id) {
            entries[count++] = gio.variant("(i@a{sv})", (int)id, menu_item_properties((int)id, names));
        }
    }
    GVariant *items = gio.array((const GVariantType *)"(ia{sv})", entries, count);
    gio.reply(call, gio.variant("(@a(ia{sv}))", items));
    gio.unref(names);
    gio.unref(ids);
}

static void menu_method(GDBusConnection *bus, const char *sender, const char *path,
    const char *interface, const char *method, GVariant *args, GDBusMethodInvocation *call, void *data)
{
    (void)bus; (void)sender; (void)path; (void)interface; (void)data;
    if (!strcmp(method, "GetLayout")) {
        int id, depth;
        GVariant *names;
        gio.get(args, "(ii@as)", &id, &depth, &names);
        if (valid_menu_id(id)) gio.reply(call, gio.variant("(u@(ia{sv}av))", 1u, menu_layout(id, depth, names)));
        else gio.reply_error(call, MENU_INTERFACE ".Error.InvalidMenuId", "Unknown menu item");
        gio.unref(names);
    } else if (!strcmp(method, "GetGroupProperties")) {
        menu_group_properties(args, call);
    } else if (!strcmp(method, "GetProperty")) {
        int id;
        const char *name;
        gio.get(args, "(i&s)", &id, &name);
        GVariant *value = valid_menu_id(id) ? menu_item_property(id, name) : NULL;
        if (value) gio.reply(call, gio.variant("(v)", value));
        else gio.reply_error(call, MENU_INTERFACE ".Error.InvalidMenuId", "Unknown menu item or property");
    } else if (!strcmp(method, "Event")) {
        if (menu_event(args)) gio.reply(call, NULL);
        else gio.reply_error(call, MENU_INTERFACE ".Error.InvalidMenuId", "Unknown menu item");
    } else if (!strcmp(method, "EventGroup")) {
        menu_group_event(args, call);
    } else if (!strcmp(method, "AboutToShowGroup")) {
        gio.reply(call, gio.variant("(@ai@ai)", empty_array("i"), empty_array("i")));
    } else {
        gio.reply(call, gio.variant("(b)", 0));
    }
}

static const DesktopInterface tray_vtable = {tray_method, tray_property, NULL, {0}};
static const DesktopInterface menu_vtable = {menu_method, menu_property, NULL, {0}};

static GVariant *call_desktop(const char *service, const char *path,
    const char *interface, const char *method, GVariant *args, const char *reply_type, int flags)
{
    return gio.call(desktop.bus, service, path, interface, method, args,
        (const GVariantType *)reply_type, flags, DESKTOP_CALL_MILLIS, NULL, NULL);
}

static void notification_signal(GDBusConnection *bus, const char *sender, const char *path,
    const char *interface, const char *signal, GVariant *args, void *data)
{
    (void)path; (void)interface; (void)data;
    if (bus != desktop.bus) return;
    const int closed = !strcmp(signal, "NotificationClosed");
    if (!closed && strcmp(signal, "ActionInvoked")) return;
    if (!sender || !gio.is_type(args, (const GVariantType *)(closed ? "(uu)" : "(us)"))) return;
    uint32_t id;
    gio.get_child(args, 0, "u", &id);
    if (!id) return;
    for (unsigned index = 0; index < DESKTOP_NOTIFICATIONS; ++index) {
        Notice *notice = &desktop.notifications[index];
        if (notice->id != id || strcmp(notice->sender, sender)) continue;
        if (closed) {
            memset(notice, 0, sizeof(*notice));
        } else {
            const char *action;
            gio.get_child(args, 1, "&s", &action);
            if (!strcmp(action, ACTION_KEY)) {
                enqueue_action(ACTION_NOTIFICATION, notice->action, id);
                notice->action = 0;
            }
        }
        return;
    }
}

static int64_t open_desktop(void)
{
    if (desktop.bus) return -EBUSY;
    if (!load_gio()) return -ENOSYS;
    char *address = gio.bus_address(DBUS_SESSION, NULL, NULL);
    if (!address) return -ENODEV;
    desktop.bus = gio.connect(address, DBUS_AUTHENTICATION_CLIENT | DBUS_MESSAGE_BUS_CONNECTION,
        NULL, NULL, NULL);
    gio.free(address);
    if (!desktop.bus) return -ENODEV;
    gio.exit_on_close(desktop.bus, 0);
    desktop.owner = pthread_self();
    desktop.subscription = gio.subscribe(desktop.bus, NULL, NOTIFY_SERVICE, NULL, NOTIFY_PATH,
        NULL, DBUS_DEFAULT_CALL_FLAGS, notification_signal, NULL, NULL);
    return 0;
}

static void unregister_tray_objects(void)
{
    for (size_t index = 0; index < sizeof(desktop.objects) / sizeof(*desktop.objects); ++index) {
        if (desktop.objects[index]) gio.unregister_object(desktop.bus, desktop.objects[index]);
        desktop.objects[index] = 0;
    }
    if (desktop.interfaces) gio.node_unref(desktop.interfaces);
    desktop.interfaces = NULL;
}

static int64_t close_desktop(void)
{
    for (unsigned index = 0; index < DESKTOP_NOTIFICATIONS; ++index) {
        const Notice *notice = &desktop.notifications[index];
        if (notice->id && !gio.is_closed(desktop.bus)) {
            gio.send(desktop.bus, notice->sender, NOTIFY_PATH, NOTIFY_SERVICE, "CloseNotification",
                gio.variant("(u)", notice->id), NULL, DBUS_NO_AUTO_START,
                DESKTOP_CALL_MILLIS, NULL, NULL, NULL);
        }
    }
    if (desktop.subscription) gio.unsubscribe(desktop.bus, desktop.subscription);
    unregister_tray_objects();
    if (!gio.is_closed(desktop.bus)) {
        gio.flush(desktop.bus, NULL, NULL);
        gio.close(desktop.bus, NULL, NULL);
    }
    gio.object_unref(desktop.bus);
    memset(&desktop, 0, sizeof(desktop));
    return 0;
}

static int register_with_watcher(const char *watcher, const char *item)
{
    GVariant *reply = call_desktop(watcher, WATCHER_PATH, watcher, "RegisterStatusNotifierItem",
        gio.variant("(s)", item), "()", DBUS_NO_AUTO_START);
    if (!reply) return 0;
    gio.unref(reply);
    return 1;
}

static int64_t register_tray(DesktopRequest request)
{
    if (desktop.objects[0]) return -EBUSY;
    uint32_t primary;
    if (!read_text(&request, desktop.id, sizeof(desktop.id)) || !desktop.id[0]
        || !read_text(&request, desktop.title, sizeof(desktop.title)) || !desktop.title[0]
        || !read_text(&request, desktop.icon, sizeof(desktop.icon)) || !desktop.icon[0]
        || !read_integer(&request, &primary) || request.next == request.end) return -EINVAL;
    const unsigned length = *request.next++;
    if (!length || length > DESKTOP_MENU_ITEMS) return -EINVAL;
    for (unsigned index = 0; index < length; ++index) {
        MenuItem *item = &desktop.menu[index];
        if (!read_integer(&request, &item->command) || !item->command
            || !read_text(&request, item->label, sizeof(item->label)) || !item->label[0]) return -EINVAL;
    }
    if (request.next != request.end) return -EINVAL;
    desktop.primary = primary;
    desktop.menu_length = length;

    desktop.interfaces = gio.node_new(desktop_interfaces, NULL);
    if (!desktop.interfaces) return -EIO;
    static const char *const names[] = {"org.kde.StatusNotifierItem",
        "org.freedesktop.StatusNotifierItem", MENU_INTERFACE};
    for (size_t index = 0; index < sizeof(names) / sizeof(*names); ++index) {
        desktop.objects[index] = gio.register_object(desktop.bus, index < 2 ? TRAY_PATH : MENU_PATH,
            gio.node_lookup(desktop.interfaces, names[index]), index < 2 ? &tray_vtable : &menu_vtable,
            NULL, NULL, NULL);
        if (!desktop.objects[index]) {
            unregister_tray_objects();
            return -EIO;
        }
    }
    /* KDE accepts an object path and uses the sender's unique name. The
       freedesktop watcher accepts the bus name for the standard item path. */
    if (!register_with_watcher("org.kde.StatusNotifierWatcher", TRAY_PATH)
        && !register_with_watcher("org.freedesktop.StatusNotifierWatcher", gio.unique_name(desktop.bus))) {
        unregister_tray_objects();
        return -ENODEV;
    }
    return 0;
}

static int64_t show_notification(DesktopRequest request, uint8_t *output, size_t capacity)
{
    if (!output || capacity < 4) return -ENOBUFS;
    char app[257], icon[129], title[513], body[4097], label[129];
    uint32_t timeout, action;
    if (!read_text(&request, app, sizeof(app)) || !app[0]
        || !read_text(&request, icon, sizeof(icon))
        || !read_text(&request, title, sizeof(title)) || !title[0]
        || !read_text(&request, body, sizeof(body))
        || !read_integer(&request, &timeout) || (timeout > INT32_MAX && timeout != UINT32_MAX)
        || !read_integer(&request, &action) || !read_text(&request, label, sizeof(label))
        || (action != 0) != (label[0] != '\0') || request.next != request.end) return -EINVAL;
    GVariant *caps = call_desktop(NOTIFY_SERVICE, NOTIFY_PATH, NOTIFY_SERVICE, "GetCapabilities",
        NULL, "(as)", DBUS_DEFAULT_CALL_FLAGS);
    if (!caps) return -ENODEV;
    GVariant *names = gio.child(caps, 0);
    const int has_action = action && contains_string(names, "actions");
    const int has_markup = contains_string(names, "body-markup");
    gio.unref(names);
    gio.unref(caps);

    GVariant *owner = call_desktop("org.freedesktop.DBus", "/org/freedesktop/DBus",
        "org.freedesktop.DBus", "GetNameOwner", gio.variant("(s)", NOTIFY_SERVICE),
        "(s)", DBUS_NO_AUTO_START);
    if (!owner) return -ENODEV;
    const char *sender;
    gio.get(owner, "(&s)", &sender);

    Notice *notice = NULL;
    for (unsigned index = 0; index < DESKTOP_NOTIFICATIONS; ++index) {
        Notice *entry = &desktop.notifications[index];
        if (entry->id && strcmp(entry->sender, sender)) memset(entry, 0, sizeof(*entry));
        if (!entry->id && !notice) notice = entry;
    }
    if (!notice) { gio.unref(owner); return -ENOBUFS; }
    if (strlen(sender) >= sizeof(notice->sender)) { gio.unref(owner); return -EIO; }

    const char *actions[] = {ACTION_KEY, label};
    char *escaped = has_markup ? gio.markup_escape(body, -1) : NULL;
    GVariant *reply = call_desktop(sender, NOTIFY_PATH, NOTIFY_SERVICE, "Notify",
        gio.variant("(susss@as@a{sv}i)", app, 0u, icon, title, escaped ? escaped : body,
            gio.strings(actions, has_action ? 2 : 0), empty_array("{sv}"),
            timeout == UINT32_MAX ? -1 : (int32_t)timeout),
        "(u)", DBUS_NO_AUTO_START);
    if (escaped) gio.free(escaped);
    if (!reply) { gio.unref(owner); return -EIO; }
    uint32_t id;
    gio.get(reply, "(u)", &id);
    gio.unref(reply);
    if (!id) { gio.unref(owner); return -EIO; }
    notice->id = id;
    notice->action = has_action ? action : 0;
    strcpy(notice->sender, sender);
    gio.unref(owner);
    put_u32(output, id);
    return 4;
}

static int64_t poll_desktop(uint8_t *output, size_t capacity)
{
    if (!output || capacity < 9) return -ENOBUFS;
    for (unsigned index = 0; index < 16 && !desktop.queued && gio.iterate(NULL, 0); ++index) {}
    if (desktop.overflow) {
        desktop.overflow = 0;
        return -ENOBUFS;
    }
    if (!desktop.queued) return 0;
    const Action action = desktop.actions[desktop.head];
    desktop.head = (desktop.head + 1) % DESKTOP_ACTIONS;
    --desktop.queued;
    output[0] = (uint8_t)action.kind;
    put_u32(output + 1, action.command);
    put_u32(output + 5, action.notice);
    return 9;
}

static int64_t desktop_command(const uint8_t *input, size_t count, uint8_t *output, size_t capacity)
{
    if (!input || !count) return -EINVAL;
    if (desktop.bus && !pthread_equal(desktop.owner, pthread_self())) return -EPERM;
    if (input[0] == DESKTOP_OPEN && count == 1) return open_desktop();
    if (!desktop.bus) return -EBADF;
    if (input[0] == DESKTOP_CLOSE && count == 1) return close_desktop();
    if (input[0] == DESKTOP_POLL && count == 1) return poll_desktop(output, capacity);
    if (gio.is_closed(desktop.bus)) return -ENODEV;
    const DesktopRequest request = {input + 1, input + count};
    if (input[0] == DESKTOP_TRAY) return register_tray(request);
    if (input[0] == DESKTOP_NOTIFY) return show_notification(request, output, capacity);
    return -EINVAL;
}

int64_t aila_bytes_v1(const uint8_t *input, size_t count, uint8_t *output, size_t capacity)
{
    pthread_mutex_lock(&desktop_lock);
    const int64_t result = desktop_command(input, count, output, capacity);
    pthread_mutex_unlock(&desktop_lock);
    return result;
}

#else
int64_t aila_bytes_v1(const uint8_t *input, size_t count, uint8_t *output, size_t capacity)
{
    (void)input; (void)count; (void)output; (void)capacity;
    return -38; // Aila's ENOSYS across platform adapters.
}
#endif
