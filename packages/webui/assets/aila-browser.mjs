export async function loadAilaModule(url, imports = {}) {
    const response = await fetch(url);
    if (!response.ok) {
        throw new Error(`Could not load the Aila module (HTTP ${response.status})`);
    }
    const { instance } = await WebAssembly.instantiateStreaming(response, imports);
    return instance.exports;
}

export const PointerKind = Object.freeze({ Down: 1, Move: 2, Up: 3, Cancel: 4 });

export function attachAilaPointer(surface, dispatch) {
    const listeners = new AbortController();
    const captured = new Map();
    const options = { signal: listeners.signal };

    function emit(kind, target, pointerId, x, y, dx = 0, dy = 0) {
        return dispatch({ kind, target, pointerId, x, y, dx, dy });
    }

    function finish(kind, pointerId, x, y) {
        const pointer = captured.get(pointerId);
        if (!pointer) return;
        captured.delete(pointerId);
        if (surface.hasPointerCapture(pointerId)) surface.releasePointerCapture(pointerId);
        emit(kind, pointer.target, pointerId, x ?? pointer.x, y ?? pointer.y);
    }

    function cancel() {
        for (const id of captured.keys()) finish(PointerKind.Cancel, id);
    }

    surface.addEventListener("pointerdown", (event) => {
        if (event.button !== 0 || captured.has(event.pointerId)) return;
        const element = event.target.closest("[data-aila-id]");
        if (!element || !surface.contains(element)) return;
        const target = Number(element.dataset.ailaId);
        if (!Number.isSafeInteger(target) || target <= 0) return;
        const x = Math.round(event.clientX);
        const y = Math.round(event.clientY);
        if (!emit(PointerKind.Down, target, event.pointerId, x, y)) return;
        try {
            surface.setPointerCapture(event.pointerId);
        } catch (error) {
            emit(PointerKind.Cancel, target, event.pointerId, x, y);
            throw error;
        }
        captured.set(event.pointerId, { target, x, y });
        event.preventDefault();
    }, options);

    surface.addEventListener("pointermove", (event) => {
        const pointer = captured.get(event.pointerId);
        if (!pointer) return;
        const x = Math.round(event.clientX);
        const y = Math.round(event.clientY);
        const dx = x - pointer.x;
        const dy = y - pointer.y;
        pointer.x = x;
        pointer.y = y;
        if (dx || dy) emit(PointerKind.Move, pointer.target, event.pointerId, x, y, dx, dy);
    }, options);

    surface.addEventListener("pointerup", (event) => {
        finish(PointerKind.Up, event.pointerId, Math.round(event.clientX), Math.round(event.clientY));
    }, options);
    surface.addEventListener("pointercancel", (event) => finish(PointerKind.Cancel, event.pointerId), options);
    surface.addEventListener("lostpointercapture", (event) => finish(PointerKind.Cancel, event.pointerId), options);

    return { cancel, close() { try { cancel(); } finally { listeners.abort(); } } };
}
