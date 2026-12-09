#ifndef AILA_GUI_WINDOW_TIMERS_H
#define AILA_GUI_WINDOW_TIMERS_H

#include <errno.h>
#include <stdint.h>

enum { GUI_TIMER_LIMIT = 64, GUI_TIMER_MAX_DELAY = 600000 };

typedef unsigned (*GuiTimeoutAdd)(unsigned, int (*)(void *), void *);
typedef int (*GuiSourceRemove)(unsigned);

typedef struct {
    uint32_t id;
    unsigned source;
    void (*emit)(void *, uint32_t);
    void *context;
} GuiTimerSlot;

typedef struct {
    uint32_t last_id;
    GuiTimerSlot slots[GUI_TIMER_LIMIT];
} GuiTimers;

static int gui_timer_fired(void *data)
{
    GuiTimerSlot *slot = data;
    const GuiTimerSlot fired = *slot;
    *slot = (GuiTimerSlot){ 0 };
    fired.emit(fired.context, fired.id);
    return 0;
}

static int64_t gui_timer_start(GuiTimers *timers, uint32_t delay,
    GuiTimeoutAdd add, void (*emit)(void *, uint32_t), void *context)
{
    if (delay < 1 || delay > GUI_TIMER_MAX_DELAY) return -EINVAL;
    if (timers->last_id == UINT32_MAX) return -EOVERFLOW;
    for (unsigned index = 0; index < GUI_TIMER_LIMIT; ++index) {
        GuiTimerSlot *slot = &timers->slots[index];
        if (slot->source) continue;
        const unsigned source = add(delay, gui_timer_fired, slot);
        if (!source) return -ENOMEM;
        *slot = (GuiTimerSlot){ ++timers->last_id, source, emit, context };
        return slot->id;
    }
    return -ENOSPC;
}

static int gui_timer_cancel(GuiTimers *timers, uint32_t id, GuiSourceRemove remove_source)
{
    if (id == 0) return -EINVAL;
    for (unsigned index = 0; index < GUI_TIMER_LIMIT; ++index) {
        GuiTimerSlot *slot = &timers->slots[index];
        if (slot->id != id) continue;
        remove_source(slot->source);
        *slot = (GuiTimerSlot){ 0 };
        return 0;
    }
    return -ENOENT;
}

static void gui_timers_clear(GuiTimers *timers, GuiSourceRemove remove_source)
{
    for (unsigned index = 0; index < GUI_TIMER_LIMIT; ++index) {
        GuiTimerSlot *slot = &timers->slots[index];
        if (slot->source) {
            remove_source(slot->source);
            *slot = (GuiTimerSlot){ 0 };
        }
    }
}

#endif
