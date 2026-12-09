export async function loadAilaModule(url, imports = {}) {
    const response = await fetch(url);
    if (!response.ok) {
        throw new Error(`Could not load the Aila module (HTTP ${response.status})`);
    }
    const { instance } = await WebAssembly.instantiateStreaming(response, imports);
    return instance.exports;
}

export function attachAilaActions(root, exports) {
    const listeners = new AbortController();
    const outputs = new Map();
    for (const output of root.querySelectorAll("output[id][data-aila-states]")) {
        const values = JSON.parse(output.dataset.ailaStates);
        const index = Number(output.dataset.ailaState);
        if (!Array.isArray(values) || !values.every((value) => typeof value === "string")
            || !Number.isInteger(index) || index < 0 || index >= values.length) {
            throw new Error(`Invalid state declaration for ${output.id}`);
        }
        outputs.set(output.id, { output, values, index });
    }
    root.addEventListener("click", (event) => {
        const button = event.target.closest("button[data-aila-action][data-aila-output]");
        if (!button || !root.contains(button) || button.matches(":disabled")) return;
        const result = outputs.get(button.dataset.ailaOutput);
        const action = exports[button.dataset.ailaAction];
        if (!result || typeof action !== "function") {
            throw new Error(`Unbound Aila action on ${button.id}`);
        }
        const next = Number(action(BigInt(result.index)));
        if (!Number.isInteger(next) || next < 0 || next >= result.values.length) {
            throw new Error(`Aila action returned an invalid state on ${button.id}`);
        }
        result.index = next;
        result.output.dataset.ailaState = String(next);
        result.output.textContent = result.values[next];
        event.preventDefault();
    }, { signal: listeners.signal });
    return () => listeners.abort();
}

export function attachAilaThemes(root, exports) {
    const listeners = new AbortController();
    const selector = "button[data-aila-theme-choice][data-aila-theme-id]";
    const options = { signal: listeners.signal };
    for (const menu of root.querySelectorAll("[data-aila-theme-menu]")) {
        const select = exports[menu.dataset.ailaThemeMenu];
        if (typeof select !== "function") throw new Error(`Unbound Aila theme menu ${menu.id}`);
        menu.addEventListener("pointerdown", (event) => {
            if (event.target.closest(selector)) event.preventDefault();
        }, options);
        menu.addEventListener("click", (event) => {
            const button = event.target.closest(selector);
            if (!button || !menu.contains(button) || button.matches(":disabled")) return;
            const index = Number(button.dataset.ailaThemeChoice);
            if (!Number.isSafeInteger(index) || index < 0 || select(BigInt(index)) !== BigInt(index)) return;
            root.dataset.ailaTheme = button.dataset.ailaThemeId;
            for (const choice of menu.querySelectorAll(selector)) {
                choice.setAttribute("aria-pressed", String(choice === button));
            }
        }, options);
    }
    return () => listeners.abort();
}

if (typeof document !== "undefined" && document.documentElement.dataset.ailaModule) {
    const root = document.documentElement;
    const exports = await loadAilaModule(root.dataset.ailaModule);
    const closeActions = attachAilaActions(root, exports);
    const closeThemes = attachAilaThemes(root, exports);
    window.addEventListener("pagehide", (event) => {
        if (event.persisted) return;
        closeActions();
        closeThemes();
    });
    root.dataset.ailaReady = "true";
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
