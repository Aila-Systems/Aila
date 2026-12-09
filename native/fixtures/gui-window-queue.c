#include "../../packages/gui/native/window-wire.h"

#include <assert.h>
#include <stdio.h>

int main(void)
{
    EventQueue queue = { 0 };
    WindowEvent scroll = { .kind = EVENT_WHEEL, .x = 20, .y = 30, .wheel_x = -5, .wheel_y = 40 };
    assert(queue_window_event(&queue, scroll));
    scroll.at_millis = 123;
    WindowEvent *queued = queue_window_event(&queue, scroll);
    assert(queue.length == 1 && queued && queued->wheel_x == -10 && queued->wheel_y == 80);
    assert(queued->at_millis == 123);

    scroll.modifiers = 1;
    assert(queue_window_event(&queue, scroll) && queue.length == 2);
    scroll.wheel_y = -40;
    assert(queue_window_event(&queue, scroll) && queue.length == 3);
    assert(queue_window_event(&queue, (WindowEvent){ .kind = EVENT_POINTER_DOWN, .detail = 1 }));
    assert(queue_window_event(&queue, scroll) && queue.length == 5);
    scroll.x += 1;
    assert(queue_window_event(&queue, scroll) && queue.length == 6);
    scroll.wheel_y = INT32_MIN;
    assert(queue_window_event(&queue, scroll) && queue.length == 7);

    WindowEvent move = { .kind = EVENT_POINTER_MOVE, .x = 1, .modifiers = 1 };
    assert(queue_window_event(&queue, move) && queue.length == 8);
    move.x = 2;
    queued = queue_window_event(&queue, move);
    assert(queued && queued->x == 2 && queue.length == 8);
    move.modifiers = 0;
    assert(queue_window_event(&queue, move) && queue.length == 9);
    puts("PASS GUI native queue coalesces compatible input and preserves event boundaries");
    return 0;
}
