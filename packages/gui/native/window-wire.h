#ifndef AILA_GUI_WINDOW_WIRE_H
#define AILA_GUI_WINDOW_WIRE_H

#include <stddef.h>
#include <stdint.h>
#include <string.h>

enum { WINDOW_OPEN = 1, WINDOW_PRESENT = 2, WINDOW_PUMP = 3,
    WINDOW_CAPTURE = 4, WINDOW_CLOSE = 5, WINDOW_NEXT = 6,
    WINDOW_REQUEST_CLOSE = 7, WINDOW_CLIPBOARD_SET = 8,
    WINDOW_CLIPBOARD_GET = 9, WINDOW_MINIMIZE = 10,
    WINDOW_MAXIMIZE = 11, WINDOW_RESTORE = 12,
    WINDOW_BEGIN_MOVE = 13, WINDOW_BEGIN_RESIZE = 14,
    WINDOW_STATE = 15, WINDOW_START_TIMER = 16, WINDOW_CANCEL_TIMER = 17,
    WINDOW_RESET_IME = 18, WINDOW_IME_CURSOR = 19,
    WINDOW_GPU_ENABLE = 20, WINDOW_PRESENT_GPU = 21, WINDOW_WAIT_EVENT = 22,
    WINDOW_PRESENT_TRACKED_GPU = 23, WINDOW_OPEN_SESSION = 24, WINDOW_SELECT = 25,
    WINDOW_HIDE = 26, WINDOW_SHOW = 27, WINDOW_SYSTEM_FRAME = 28,
    WINDOW_PRESENT_TRACKED_CPU = 29, WINDOW_PRESENT_CPU_PATCH = 30, WINDOW_PRESENT_CPU_SCROLL = 31 };
enum { EVENT_OPENED = 1, EVENT_RESIZED = 2, EVENT_POINTER_MOVE = 3,
    EVENT_POINTER_DOWN = 4, EVENT_POINTER_UP = 5, EVENT_KEY_DOWN = 6,
    EVENT_KEY_UP = 7, EVENT_TEXT_COMMITTED = 8, EVENT_CLOSE_REQUESTED = 9,
    EVENT_CLOSED = 10, EVENT_COMPOSITION_CHANGED = 11,
    EVENT_COMPOSITION_ENDED = 12, EVENT_FOCUS_ENTERED = 13,
    EVENT_FOCUS_LEFT = 14, EVENT_TIMER_FIRED = 15, EVENT_WHEEL = 16,
    EVENT_GPU_LOST = 17, EVENT_GPU_PRESENTED = 18, EVENT_POINTER_LEAVE = 19 };

/* Error codes on the byte protocol are independent of the host CRT. */
enum { WINDOW_NO_BUFFER = 105, WINDOW_STALE_FRAME = 116, WINDOW_GPU_UNAVAILABLE = 38 };
enum { WINDOW_OPEN_REPLY = 8, WINDOW_OPEN_SURFACE_REPLY = 16, WINDOW_SCALE_LIMIT = 1024,
    WINDOW_MAX_WAIT = 60000, WINDOW_TRACKED_CPU_HEADER = 13, WINDOW_CPU_PATCH_HEADER = 37 };

typedef struct { uint16_t top, bottom; } WindowScale;

typedef struct {
    uint8_t kind;
    uint64_t at_millis;
    int32_t x, y, wheel_x, wheel_y;
    uint32_t width, height, surface_width, surface_height, detail, modifiers;
    WindowScale scale;
    int32_t root_x, root_y;
    uint32_t native_time;
    char key[64];
    char text[4096];
} WindowEvent;

typedef struct {
    WindowEvent entries[64];
    unsigned head, length;
    int overflow;
} EventQueue;

static inline uint16_t get_u16(const uint8_t *input)
{
    return (uint16_t)input[0] | (uint16_t)input[1] << 8;
}

static inline uint32_t get_u32(const uint8_t *input)
{
    return (uint32_t)input[0] | (uint32_t)input[1] << 8
        | (uint32_t)input[2] << 16 | (uint32_t)input[3] << 24;
}

static inline uint64_t get_u64(const uint8_t *input)
{
    return get_u32(input) | (uint64_t)get_u32(input + 4) << 32;
}

static inline void put_u32(uint8_t *output, uint32_t value)
{
    output[0] = (uint8_t)value;
    output[1] = (uint8_t)(value >> 8);
    output[2] = (uint8_t)(value >> 16);
    output[3] = (uint8_t)(value >> 24);
}

static inline void put_u16(uint8_t **output, uint16_t value)
{
    *(*output)++ = (uint8_t)value;
    *(*output)++ = (uint8_t)(value >> 8);
}

static inline void put_u32_at(uint8_t **output, uint32_t value)
{
    put_u32(*output, value);
    *output += 4;
}

static inline void put_u64(uint8_t **output, uint64_t value)
{
    put_u32_at(output, (uint32_t)value);
    put_u32_at(output, (uint32_t)(value >> 32));
}

static inline uint32_t scale_gcd(uint32_t top, uint32_t bottom)
{
    while (bottom) {
        const uint32_t remainder = top % bottom;
        top = bottom;
        bottom = remainder;
    }
    return top;
}

static inline WindowScale window_scale(uint32_t top, uint32_t bottom)
{
    if (!top || !bottom) return (WindowScale){ 0, 0 };
    if (top > WINDOW_SCALE_LIMIT || bottom > WINDOW_SCALE_LIMIT) {
        const uint32_t factor = scale_gcd(top, bottom);
        top /= factor;
        bottom /= factor;
    }
    if (top > UINT16_MAX || bottom > UINT16_MAX) return (WindowScale){ 0, 0 };
    return (WindowScale){ (uint16_t)top, (uint16_t)bottom };
}

static inline int same_window_scale(WindowScale first, WindowScale second)
{
    return first.top == second.top && first.bottom == second.bottom;
}

static inline int64_t encode_window_open(uint8_t *output, size_t capacity,
    uint32_t id, uint32_t device_scale, uint32_t width, uint32_t height, WindowScale scale)
{
    put_u32_at(&output, id);
    if (capacity < WINDOW_OPEN_SURFACE_REPLY) {
        put_u32_at(&output, device_scale);
        return WINDOW_OPEN_REPLY;
    }
    put_u32_at(&output, width);
    put_u32_at(&output, height);
    put_u16(&output, scale.top);
    put_u16(&output, scale.bottom);
    return WINDOW_OPEN_SURFACE_REPLY;
}

static inline int same_wheel_direction(int32_t first, int32_t second)
{
    return (first > 0) == (second > 0) && (first < 0) == (second < 0);
}

static inline int combine_wheel_event(const WindowEvent *last, WindowEvent *event)
{
    if (last->x != event->x || last->y != event->y || last->modifiers != event->modifiers
        || !same_wheel_direction(last->wheel_x, event->wheel_x)
        || !same_wheel_direction(last->wheel_y, event->wheel_y)) return 0;
    const int64_t x = (int64_t)last->wheel_x + event->wheel_x;
    const int64_t y = (int64_t)last->wheel_y + event->wheel_y;
    if (x < INT32_MIN || x > INT32_MAX || y < INT32_MIN || y > INT32_MAX) return 0;
    event->wheel_x = (int32_t)x;
    event->wheel_y = (int32_t)y;
    return 1;
}

static inline WindowEvent *queue_window_event(EventQueue *queue, WindowEvent event)
{
    if (queue->length) {
        WindowEvent *last = &queue->entries[(queue->head + queue->length - 1) % 64];
        if (last->kind == event.kind && (event.kind == EVENT_RESIZED
            || (event.kind == EVENT_POINTER_MOVE && last->modifiers == event.modifiers)
            || (event.kind == EVENT_WHEEL && combine_wheel_event(last, &event)))) {
            *last = event;
            return last;
        }
    }
    if (queue->length == 64) {
        if (event.kind != EVENT_POINTER_MOVE) queue->overflow = 1;
        return NULL;
    }
    WindowEvent *queued = &queue->entries[(queue->head + queue->length) % 64];
    *queued = event;
    ++queue->length;
    return queued;
}

static inline int64_t encode_window_event(const WindowEvent *event, uint32_t id,
    WindowScale scale, uint8_t *output, size_t capacity)
{
    const size_t key_length = strlen(event->key);
    const size_t text_length = strlen(event->text);
    const size_t length = 45 + key_length + text_length;
    if (capacity < length) return -WINDOW_NO_BUFFER;
    uint8_t *cursor = output;
    *cursor++ = event->kind;
    put_u64(&cursor, event->at_millis);
    put_u32_at(&cursor, id);
    put_u32_at(&cursor, (uint32_t)event->x);
    put_u32_at(&cursor, (uint32_t)event->y);
    put_u32_at(&cursor, event->kind == EVENT_WHEEL ? (uint32_t)event->wheel_x : event->width);
    put_u32_at(&cursor, event->kind == EVENT_WHEEL ? (uint32_t)event->wheel_y : event->height);
    if (event->kind == EVENT_RESIZED) scale = event->scale;
    put_u16(&cursor, scale.top);
    put_u16(&cursor, scale.bottom);
    put_u32_at(&cursor, event->kind == EVENT_RESIZED ? event->surface_width : event->detail);
    put_u32_at(&cursor, event->kind == EVENT_RESIZED ? event->surface_height : event->modifiers);
    put_u16(&cursor, (uint16_t)key_length);
    put_u16(&cursor, (uint16_t)text_length);
    memcpy(cursor, event->key, key_length);
    memcpy(cursor + key_length, event->text, text_length);
    return (int64_t)length;
}

#endif
