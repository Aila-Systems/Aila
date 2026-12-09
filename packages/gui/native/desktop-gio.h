#ifndef AILA_GUI_DESKTOP_GIO_H
#define AILA_GUI_DESKTOP_GIO_H

#include <dlfcn.h>

/* The GUI SDK loads GIO at runtime, just as the window adapter loads GTK. */
typedef struct _GError GError;
typedef struct _GVariant GVariant;
typedef struct _GVariantType GVariantType;
typedef struct _GDBusConnection GDBusConnection;
typedef struct _GDBusNodeInfo GDBusNodeInfo;
typedef struct _GDBusInterfaceInfo GDBusInterfaceInfo;
typedef struct _GDBusMethodInvocation GDBusMethodInvocation;
typedef struct _GMainContext GMainContext;
typedef struct _GCancellable GCancellable;
typedef struct _GDBusAuthObserver GDBusAuthObserver;
typedef struct _GObject GObject;
typedef struct _GAsyncResult GAsyncResult;

typedef void (*DesktopMethod)(GDBusConnection *, const char *, const char *,
    const char *, const char *, GVariant *, GDBusMethodInvocation *, void *);
typedef GVariant *(*DesktopProperty)(GDBusConnection *, const char *, const char *,
    const char *, const char *, GError **, void *);
typedef int (*DesktopSetProperty)(GDBusConnection *, const char *, const char *,
    const char *, const char *, GVariant *, GError **, void *);
typedef void (*DesktopSignal)(GDBusConnection *, const char *, const char *,
    const char *, const char *, GVariant *, void *);
typedef void (*DesktopDestroy)(void *);
typedef void (*DesktopAsyncReady)(GObject *, GAsyncResult *, void *);

typedef struct _GDBusInterfaceVTable {
    DesktopMethod method_call;
    DesktopProperty get_property;
    DesktopSetProperty set_property;
    void *padding[8];
} DesktopInterface;

#define DESKTOP_GIO_SYMBOLS(X) \
    X(char *, bus_address, g_dbus_address_get_for_bus_sync, (int, GCancellable *, GError **)) \
    X(GDBusConnection *, connect, g_dbus_connection_new_for_address_sync, \
        (const char *, int, GDBusAuthObserver *, GCancellable *, GError **)) \
    X(void, exit_on_close, g_dbus_connection_set_exit_on_close, (GDBusConnection *, int)) \
    X(int, is_closed, g_dbus_connection_is_closed, (GDBusConnection *)) \
    X(int, close, g_dbus_connection_close_sync, (GDBusConnection *, GCancellable *, GError **)) \
    X(int, flush, g_dbus_connection_flush_sync, (GDBusConnection *, GCancellable *, GError **)) \
    X(const char *, unique_name, g_dbus_connection_get_unique_name, (GDBusConnection *)) \
    X(GVariant *, call, g_dbus_connection_call_sync, \
        (GDBusConnection *, const char *, const char *, const char *, const char *, \
         GVariant *, const GVariantType *, int, int, GCancellable *, GError **)) \
    X(void, send, g_dbus_connection_call, \
        (GDBusConnection *, const char *, const char *, const char *, const char *, \
         GVariant *, const GVariantType *, int, int, GCancellable *, DesktopAsyncReady, void *)) \
    X(GDBusNodeInfo *, node_new, g_dbus_node_info_new_for_xml, (const char *, GError **)) \
    X(GDBusInterfaceInfo *, node_lookup, g_dbus_node_info_lookup_interface, \
        (GDBusNodeInfo *, const char *)) \
    X(void, node_unref, g_dbus_node_info_unref, (GDBusNodeInfo *)) \
    X(unsigned, register_object, g_dbus_connection_register_object, \
        (GDBusConnection *, const char *, GDBusInterfaceInfo *, const DesktopInterface *, \
         void *, DesktopDestroy, GError **)) \
    X(int, unregister_object, g_dbus_connection_unregister_object, (GDBusConnection *, unsigned)) \
    X(unsigned, subscribe, g_dbus_connection_signal_subscribe, \
        (GDBusConnection *, const char *, const char *, const char *, const char *, const char *, \
         int, DesktopSignal, void *, DesktopDestroy)) \
    X(void, unsubscribe, g_dbus_connection_signal_unsubscribe, (GDBusConnection *, unsigned)) \
    X(void, reply, g_dbus_method_invocation_return_value, (GDBusMethodInvocation *, GVariant *)) \
    X(void, reply_error, g_dbus_method_invocation_return_dbus_error, \
        (GDBusMethodInvocation *, const char *, const char *)) \
    X(void, object_unref, g_object_unref, (void *)) \
    X(int, iterate, g_main_context_iteration, (GMainContext *, int)) \
    X(void, free, g_free, (void *)) \
    X(int, utf8_valid, g_utf8_validate, (const char *, intptr_t, const char **)) \
    X(char *, markup_escape, g_markup_escape_text, (const char *, intptr_t)) \
    X(GVariant *, variant, g_variant_new, (const char *, ...)) \
    X(GVariant *, array, g_variant_new_array, (const GVariantType *, GVariant *const *, size_t)) \
    X(GVariant *, box, g_variant_new_variant, (GVariant *)) \
    X(GVariant *, strings, g_variant_new_strv, (const char *const *, intptr_t)) \
    X(int, is_type, g_variant_is_of_type, (GVariant *, const GVariantType *)) \
    X(void, get, g_variant_get, (GVariant *, const char *, ...)) \
    X(void, get_child, g_variant_get_child, (GVariant *, size_t, const char *, ...)) \
    X(GVariant *, child, g_variant_get_child_value, (GVariant *, size_t)) \
    X(size_t, children, g_variant_n_children, (GVariant *)) \
    X(void, unref, g_variant_unref, (GVariant *))

static struct {
    void *library;
#define DESKTOP_DECLARE(type, name, symbol, arguments) type (*name) arguments;
    DESKTOP_GIO_SYMBOLS(DESKTOP_DECLARE)
#undef DESKTOP_DECLARE
} gio;

static int load_gio(void)
{
    if (gio.library) return 1;
    void *library = dlopen("libgio-2.0.so.0", RTLD_NOW | RTLD_LOCAL);
    if (!library) return 0;
#define DESKTOP_LOAD(type, name, symbol, arguments) \
    gio.name = (__typeof__(gio.name))dlsym(library, #symbol); \
    if (!gio.name) { dlclose(library); return 0; }
    DESKTOP_GIO_SYMBOLS(DESKTOP_LOAD)
#undef DESKTOP_LOAD
    gio.library = library;
    return 1;
}
#undef DESKTOP_GIO_SYMBOLS

#endif
