#ifndef AILA_GUI_GPU_ATLAS_H
#define AILA_GUI_GPU_ATLAS_H

#include <stddef.h>
#include <stdint.h>

typedef struct GuiGpuAtlas GuiGpuAtlas;

typedef struct {
    uint64_t prepare_ns;
    uint64_t upload_ns;
    uint64_t submit_ns;
    size_t texture_bytes;
    size_t texture_upload_bytes;
    size_t vertex_bytes;
    size_t vertex_capacity_bytes;
    size_t commands;
    size_t masks;
} GuiGpuAtlasStats;

/* Use the current GLES context and its bound framebuffer. The caller owns
 * the context, makes it current, and chooses when to swap or read pixels. */
int gui_gpu_atlas_create(GuiGpuAtlas **out);
int gui_gpu_atlas_draw(GuiGpuAtlas *atlas, const uint8_t *packet, size_t length,
    uint32_t width, uint32_t height, GuiGpuAtlasStats *stats);
/* Pass 0 after the owning context has been lost or destroyed. */
void gui_gpu_atlas_destroy(GuiGpuAtlas *atlas, int context_current);

#endif
