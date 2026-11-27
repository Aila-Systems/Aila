#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

/* GTK 3 and WebKitGTK 4.1 are loaded at runtime by this byte-ABI adapter. */
typedef struct GtkWidget GtkWidget;
typedef struct WebKitWebView WebKitWebView;
typedef struct WebKitWebContext WebKitWebContext;
typedef struct WebKitUserContentManager WebKitUserContentManager;
typedef struct WebKitScriptMessageReply WebKitScriptMessageReply;
typedef struct WebKitPolicyDecision WebKitPolicyDecision;
typedef struct WebKitNavigationAction WebKitNavigationAction;
typedef struct WebKitURIRequest WebKitURIRequest;
typedef struct WebKitSettings WebKitSettings;
typedef struct WebKitPermissionRequest WebKitPermissionRequest;
typedef struct JSCValue JSCValue;
typedef struct JSCContext JSCContext;
typedef struct GBytes GBytes;
typedef struct GError GError;

#define API(F) \
    F(int, gtk_init_check, (int *, char ***)) \
    F(GtkWidget *, gtk_window_new, (int)) \
    F(void, gtk_window_set_default_size, (GtkWidget *, int, int)) \
    F(void, gtk_window_set_title, (GtkWidget *, const char *)) \
    F(void, gtk_container_add, (GtkWidget *, WebKitWebView *)) \
    F(void, gtk_widget_show_all, (GtkWidget *)) \
    F(void, gtk_widget_grab_focus, (WebKitWebView *)) \
    F(void, gtk_widget_destroy, (GtkWidget *)) \
    F(int, gtk_main_iteration_do, (int)) \
    F(void *, g_object_new, (size_t, const char *, ...)) \
    F(void *, g_object_ref_sink, (void *)) \
    F(void *, g_object_ref, (void *)) \
    F(void, g_object_unref, (void *)) \
    F(unsigned long, g_signal_connect_data, (void *, const char *, void (*)(void), void *, void *, int)) \
    F(unsigned int, g_signal_handlers_disconnect_matched, (void *, int, unsigned int, unsigned long, void *, void *, void *)) \
    F(int, g_utf8_validate, (const char *, long, const char **)) \
    F(const void *, g_bytes_get_data, (GBytes *, size_t *)) \
    F(void, g_bytes_unref, (GBytes *)) \
    F(WebKitWebContext *, webkit_web_context_new_ephemeral, (void)) \
    F(WebKitUserContentManager *, webkit_user_content_manager_new, (void)) \
    F(int, webkit_user_content_manager_register_script_message_handler_with_reply, \
        (WebKitUserContentManager *, const char *, const char *)) \
    F(size_t, webkit_web_view_get_type, (void)) \
    F(void, webkit_web_view_load_html, (WebKitWebView *, const char *, const char *)) \
    F(const char *, webkit_web_view_get_title, (WebKitWebView *)) \
    F(WebKitSettings *, webkit_web_view_get_settings, (WebKitWebView *)) \
    F(void, webkit_settings_set_enable_webrtc, (WebKitSettings *, int)) \
    F(void, webkit_settings_set_enable_media_stream, (WebKitSettings *, int)) \
    F(void, webkit_permission_request_deny, (WebKitPermissionRequest *)) \
    F(WebKitNavigationAction *, webkit_navigation_policy_decision_get_navigation_action, (WebKitPolicyDecision *)) \
    F(WebKitURIRequest *, webkit_navigation_action_get_request, (WebKitNavigationAction *)) \
    F(const char *, webkit_uri_request_get_uri, (WebKitURIRequest *)) \
    F(void, webkit_policy_decision_ignore, (WebKitPolicyDecision *)) \
    F(WebKitScriptMessageReply *, webkit_script_message_reply_ref, (WebKitScriptMessageReply *)) \
    F(void, webkit_script_message_reply_unref, (WebKitScriptMessageReply *)) \
    F(void, webkit_script_message_reply_return_error_message, (WebKitScriptMessageReply *, const char *)) \
    F(void, webkit_script_message_reply_return_value, (WebKitScriptMessageReply *, JSCValue *)) \
    F(int, jsc_value_is_string, (JSCValue *)) \
    F(GBytes *, jsc_value_to_string_as_bytes, (JSCValue *)) \
    F(JSCContext *, jsc_value_get_context, (JSCValue *)) \
    F(JSCValue *, jsc_value_new_string, (JSCContext *, const char *))

static struct {
#define DECLARE(type, name, args) type (*name) args;
    API(DECLARE)
#undef DECLARE
} api;

enum { OPEN = 1, NEXT = 2, REPLY = 3, CLOSE = 4 };
enum { NAVIGATION = 0, NEW_WINDOW = 1 };
enum { MATCH_SIGNAL_DATA = 1 << 4 };
enum { MAX_TITLE = 256, MAX_HTML = 256 * 1024, MAX_MESSAGE = 128, MAX_REPLY = 4096 };

static pthread_mutex_t ui_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_t ui_thread;
static int gtk_ready;

static struct {
    GtkWidget *window;
    WebKitWebView *view;
    WebKitUserContentManager *manager;
    WebKitScriptMessageReply *reply;
    JSCContext *js;
    uint8_t message[MAX_MESSAGE];
    size_t size;
    int dispatched;
    int closed;
    int failed;
    int initial_navigation;
} session;

static int load_api(void)
{
    static int ready;
    if (ready)
        return 1;
    void *library = dlopen("libwebkit2gtk-4.1.so.0", RTLD_NOW | RTLD_LOCAL | RTLD_NODELETE);
    if (library == NULL)
        return 0;
#define LOAD(type, name, args) \
    api.name = (type (*) args)dlsym(library, #name); \
    if (api.name == NULL) { dlclose(library); return 0; }
    API(LOAD)
#undef LOAD
    ready = 1;
    return 1;
}

static int valid_text(const uint8_t *text, size_t length)
{
    return length > 0 && api.g_utf8_validate((const char *)text, (long)length, NULL);
}

static void release_message(void)
{
    api.webkit_script_message_reply_unref(session.reply);
    api.g_object_unref(session.js);
    session.reply = NULL;
    session.js = NULL;
    session.size = 0;
    session.dispatched = 0;
}

static int on_message(WebKitUserContentManager *manager, JSCValue *value,
                      WebKitScriptMessageReply *reply, void *data)
{
    (void)manager;
    (void)data;
    if (session.closed || session.failed || session.reply || !api.jsc_value_is_string(value)) {
        api.webkit_script_message_reply_return_error_message(reply, "AILang bridge is busy or the message is invalid");
        return 1;
    }
    GBytes *bytes = api.jsc_value_to_string_as_bytes(value);
    size_t size;
    const uint8_t *message = api.g_bytes_get_data(bytes, &size);
    if (size > MAX_MESSAGE || !valid_text(message, size)) {
        api.webkit_script_message_reply_return_error_message(reply, "Expected a nonempty UTF-8 command of at most 128 bytes");
    } else {
        memcpy(session.message, message, size);
        session.size = size;
        session.js = api.g_object_ref(api.jsc_value_get_context(value));
        session.reply = api.webkit_script_message_reply_ref(reply);
    }
    api.g_bytes_unref(bytes);
    return 1;
}

static void on_destroy(GtkWidget *window, void *data)
{
    (void)window;
    (void)data;
    session.closed = 1;
}

static void on_title(WebKitWebView *view, void *property, void *data)
{
    (void)property;
    (void)data;
    const char *title = api.webkit_web_view_get_title(view);
    if (!session.closed && title && *title && strlen(title) <= MAX_TITLE)
        api.gtk_window_set_title(session.window, title);
}

static int on_policy(WebKitWebView *view, WebKitPolicyDecision *decision, int type, void *data)
{
    (void)view;
    (void)data;
    if (type == NAVIGATION && session.initial_navigation) {
        WebKitNavigationAction *action = api.webkit_navigation_policy_decision_get_navigation_action(decision);
        WebKitURIRequest *request = api.webkit_navigation_action_get_request(action);
        const char *uri = api.webkit_uri_request_get_uri(request);
        if (uri && strcmp(uri, "about:blank") == 0) {
            session.initial_navigation = 0;
            return 0;
        }
    }
    if (type != NAVIGATION && type != NEW_WINDOW)
        return 0;
    api.webkit_policy_decision_ignore(decision);
    return 1;
}

static int on_load_failed(WebKitWebView *view, int event, const char *uri, GError *error, void *data)
{
    (void)view;
    (void)event;
    (void)uri;
    (void)error;
    (void)data;
    session.failed = 1;
    return 1;
}

static void on_process_terminated(WebKitWebView *view, int reason, void *data)
{
    (void)view;
    (void)reason;
    (void)data;
    session.failed = 1;
}

static int on_permission(WebKitWebView *view, WebKitPermissionRequest *request, void *data)
{
    (void)view;
    (void)data;
    api.webkit_permission_request_deny(request);
    return 1;
}

static void close_window(void)
{
    if (session.reply) {
        api.webkit_script_message_reply_return_error_message(session.reply, "AILang window closed");
        release_message();
    }
    api.g_signal_handlers_disconnect_matched(session.window, MATCH_SIGNAL_DATA, 0, 0, NULL, NULL, &session);
    api.g_signal_handlers_disconnect_matched(session.view, MATCH_SIGNAL_DATA, 0, 0, NULL, NULL, &session);
    api.g_signal_handlers_disconnect_matched(session.manager, MATCH_SIGNAL_DATA, 0, 0, NULL, NULL, &session);
    if (!session.closed)
        api.gtk_widget_destroy(session.window);
    api.g_object_unref(session.window);
    api.g_object_unref(session.view);
    api.g_object_unref(session.manager);
    memset(&session, 0, sizeof(session));
}

static unsigned read_u16(const uint8_t *bytes)
{
    return bytes[0] + 256u * bytes[1];
}

static int open_window(const uint8_t *input, size_t count)
{
    if (session.window)
        return -EBUSY;
    if (count < 7)
        return -EINVAL;
    unsigned width = read_u16(input + 1);
    unsigned height = read_u16(input + 3);
    size_t title_length = read_u16(input + 5);
    if (!width || !height || title_length > MAX_TITLE || title_length > count - 7)
        return -EINVAL;
    size_t html_length = count - 7 - title_length;
    if (html_length > MAX_HTML)
        return -E2BIG;
    const uint8_t *title = input + 7;
    const uint8_t *html = title + title_length;
    if (!load_api())
        return -ENOSYS;
    if (!valid_text(title, title_length) || !valid_text(html, html_length))
        return -EINVAL;
    if (!gtk_ready) {
        if (!api.gtk_init_check(NULL, NULL))
            return -ENODEV;
        ui_thread = pthread_self();
        gtk_ready = 1;
    }

    char *document = malloc(html_length + 1);
    if (document == NULL)
        return -ENOMEM;
    memcpy(document, html, html_length);
    document[html_length] = 0;
    char label[MAX_TITLE + 1];
    memcpy(label, title, title_length);
    label[title_length] = 0;

    static const char csp[] =
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "connect-src 'none'; frame-src 'none'; form-action 'none'; base-uri 'none'";
    WebKitWebContext *context = api.webkit_web_context_new_ephemeral();
    session.manager = api.webkit_user_content_manager_new();
    session.view = api.g_object_ref_sink(api.g_object_new(api.webkit_web_view_get_type(),
        "web-context", context, "user-content-manager", session.manager,
        "default-content-security-policy", csp, NULL));
    api.g_object_unref(context);
    WebKitSettings *settings = api.webkit_web_view_get_settings(session.view);
    api.webkit_settings_set_enable_webrtc(settings, 0);
    api.webkit_settings_set_enable_media_stream(settings, 0);
    session.window = api.g_object_ref_sink(api.gtk_window_new(0));
    session.initial_navigation = 1;
    api.gtk_window_set_title(session.window, label);
    api.gtk_window_set_default_size(session.window, (int)width, (int)height);
    api.gtk_container_add(session.window, session.view);
#define CONNECT(instance, signal, callback) \
    api.g_signal_connect_data(instance, signal, (void (*)(void))callback, &session, NULL, 0)
    CONNECT(session.window, "destroy", on_destroy);
    CONNECT(session.view, "notify::title", on_title);
    CONNECT(session.view, "decide-policy", on_policy);
    CONNECT(session.view, "load-failed", on_load_failed);
    CONNECT(session.view, "web-process-terminated", on_process_terminated);
    CONNECT(session.view, "permission-request", on_permission);
    CONNECT(session.manager, "script-message-with-reply-received::ail", on_message);
#undef CONNECT
    if (!api.webkit_user_content_manager_register_script_message_handler_with_reply(session.manager, "ail", NULL)) {
        close_window();
        free(document);
        return -EIO;
    }
    api.webkit_web_view_load_html(session.view, document, NULL);
    free(document);
    api.gtk_widget_show_all(session.window);
    api.gtk_widget_grab_focus(session.view);
    return 0;
}

static int64_t next_message(uint8_t *output, size_t capacity)
{
    if (session.dispatched)
        return -EBUSY;
    while (!session.closed && !session.failed && !session.reply)
        api.gtk_main_iteration_do(1);
    if (session.failed)
        return -EIO;
    if (session.closed)
        return 0;
    if (capacity < session.size)
        return -ENOBUFS;
    memcpy(output, session.message, session.size);
    session.dispatched = 1;
    return (int64_t)session.size;
}

static int reply_message(const uint8_t *message, size_t length)
{
    if (!session.dispatched)
        return -EINVAL;
    if (length > MAX_REPLY || !valid_text(message, length))
        return -EINVAL;
    char response[MAX_REPLY + 1];
    memcpy(response, message, length);
    response[length] = 0;
    JSCValue *value = api.jsc_value_new_string(session.js, response);
    api.webkit_script_message_reply_return_value(session.reply, value);
    api.g_object_unref(value);
    release_message();
    return 0;
}

static int64_t dispatch(const uint8_t *input, size_t count, uint8_t *output, size_t capacity)
{
    if (!count)
        return -EINVAL;
    if (input[0] == OPEN)
        return open_window(input, count);
    if (input[0] == CLOSE && count == 1) {
        if (session.window)
            close_window();
        return 0;
    }
    if (!session.window)
        return -EBADF;
    if (input[0] == NEXT && count == 1)
        return next_message(output, capacity);
    if (input[0] == REPLY)
        return reply_message(input + 1, count - 1);
    return -EINVAL;
}

int64_t ailang_bytes_v1(const uint8_t *input, size_t count, uint8_t *output, size_t capacity)
{
    const int locked = pthread_mutex_trylock(&ui_lock);
    if (locked != 0)
        return -locked;
    int64_t result = -EPERM;
    if (!gtk_ready || pthread_equal(pthread_self(), ui_thread))
        result = dispatch(input, count, output, capacity);
    pthread_mutex_unlock(&ui_lock);
    return result;
}
