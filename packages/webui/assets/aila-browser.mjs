export async function loadAilaModule(url, imports = {}) {
    const response = await fetch(url);
    if (!response.ok) {
        throw new Error(`Could not load the Aila module (HTTP ${response.status})`);
    }
    const { instance } = await WebAssembly.instantiateStreaming(response, imports);
    return instance.exports;
}

const windowSelector = "main[data-aila-window]";
const maxI64 = (1n << 63n) - 1n;
const cellBytes = 8;

function windowBindingNumber(value, minimum, name, id) {
    if (typeof value !== "string" || !/^(0|[1-9][0-9]{0,18})$/.test(value)) {
        throw new Error(`Invalid Aila window ${name} on ${id}`);
    }
    const number = BigInt(value);
    if (number < minimum || number > maxI64) {
        throw new Error(`Invalid Aila window ${name} on ${id}`);
    }
    return number;
}

function windowOutput(exports) {
    const { memory, ailaWindowOutputStart, ailaWindowOutputCapacity, ailaWindowClick } = exports;
    if (!(memory instanceof WebAssembly.Memory) || typeof ailaWindowOutputStart !== "function"
        || typeof ailaWindowOutputCapacity !== "function" || typeof ailaWindowClick !== "function") {
        throw new Error("Incomplete Aila window Wasm exports");
    }
    const start = ailaWindowOutputStart();
    const capacity = ailaWindowOutputCapacity();
    const cells = BigInt(Math.floor(memory.buffer.byteLength / cellBytes));
    if (typeof start !== "bigint" || typeof capacity !== "bigint" || start < 0n || capacity < 0n
        || start + capacity + 1n > cells) {
        throw new Error("Invalid Aila window output range");
    }
    const offset = Number(start) * cellBytes;
    const length = (Number(capacity) + 1) * cellBytes;
    return { ailaWindowClick, capacity, view: () => new DataView(memory.buffer, offset, length) };
}

function readWindowLabel(view, capacity, id) {
    const size = view.getBigInt64(0, true);
    if (size < 0n || size > capacity) throw new Error(`Invalid Aila window label length on ${id}`);
    let label = "";
    const end = (Number(size) + 1) * cellBytes;
    for (let offset = cellBytes; offset < end; offset += cellBytes) {
        const scalar = view.getBigInt64(offset, true);
        if (scalar <= 0n || scalar > 0x10ffffn || (scalar >= 0xd800n && scalar <= 0xdfffn)) {
            throw new Error(`Invalid Aila window character on ${id}`);
        }
        label += String.fromCodePoint(Number(scalar));
    }
    return label;
}

export function attachAilaWindow(root, exports) {
    if (!root.matches(windowSelector)) throw new Error("Invalid Aila window element");

    const ids = new Set();
    for (const element of [root, ...root.querySelectorAll("[id]")]) {
        if (element.closest(windowSelector) !== root) continue;
        const id = element.id;
        if (!id || /[\t\n\f\r ]/.test(id) || ids.has(id)) throw new Error(`Invalid Aila window DOM id ${id}`);
        ids.add(id);
    }

    const controls = new Set();
    const bindings = new Map();
    for (const button of root.querySelectorAll("[data-aila-click], [data-aila-control]")) {
        if (button.closest(windowSelector) !== root) continue;
        if (!button.matches("button") || !button.id) throw new Error("Invalid Aila window button");
        const command = windowBindingNumber(button.dataset.ailaClick, 1n, "command", button.id);
        const control = windowBindingNumber(button.dataset.ailaControl, 0n, "control", button.id);
        if (controls.has(control)) throw new Error(`Duplicate Aila window control on ${button.id}`);
        controls.add(control);
        bindings.set(button, { command, control });
    }

    const output = windowOutput(exports);
    const states = new Map();
    const listeners = new AbortController();
    root.addEventListener("click", (event) => {
        const button = event.target instanceof Element ? event.target.closest("button") : null;
        const binding = bindings.get(button);
        if (!binding || button.closest(windowSelector) !== root || button.matches(":disabled")) return;
        event.preventDefault();
        const { command, control } = binding;
        // A successful call must write a length, including for an empty label.
        output.view().setBigInt64(0, -1n, true);
        const next = output.ailaWindowClick(command, control, states.get(command) ?? 0n);
        if (typeof next !== "bigint" || next < 0n || next > maxI64) {
            throw new Error(`Aila window click failed on ${button.id}: ${next}`);
        }
        const label = readWindowLabel(output.view(), output.capacity, button.id);
        button.textContent = label;
        states.set(command, next);
    }, { signal: listeners.signal });
    return () => listeners.abort();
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
            for (const choice of root.querySelectorAll(selector)) {
                choice.setAttribute("aria-pressed", String(choice.dataset.ailaThemeId === button.dataset.ailaThemeId));
            }
        }, options);
    }
    return () => listeners.abort();
}

export function attachAilaForms(root, exports) {
    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    for (const form of root.querySelectorAll("form[data-aila-form]")) {
        const dispatch = exports[form.dataset.ailaForm];
        const scan = exports[form.dataset.ailaFormScan];
        const required = form.querySelector("input[required]");
        const status = form.querySelector("output[data-aila-form-states]");
        const cancel = form.querySelector("button[data-aila-cancel]");
        if (typeof dispatch !== "function" || typeof scan !== "function" || !required || !status || !cancel) {
            throw new Error(`Incomplete Aila form binding on ${form.id}`);
        }
        const labels = JSON.parse(status.dataset.ailaFormStates);
        const controls = Array.from(form.elements).filter((element) =>
            element.matches("textarea, select, input:not([type=file])")
        );
        const capture = () => controls.map((control) => ({
            value: control.value,
            checked: control.matches("input[type=checkbox], input[type=radio]") ? control.checked : null,
        }));
        let saved = capture();
        let composing = false;

        function execute(command) {
            let present = 0n;
            if (command === 1n) {
                for (const scalar of required.value) present = scan(present, BigInt(scalar.codePointAt(0)));
            }
            const outcome = Number(dispatch(command, present, composing ? 1n : 0n));
            if (outcome === -1) return;
            if (outcome === 0) {
                required.setAttribute("aria-invalid", "true");
                required.focus();
            } else {
                required.setAttribute("aria-invalid", "false");
                if (outcome === 1) saved = capture();
                else if (outcome === 2) {
                    for (const [index, control] of controls.entries()) {
                        const state = saved[index];
                        control.value = state.value;
                        if (state.checked !== null) control.checked = state.checked;
                    }
                } else {
                    throw new Error(`Aila form returned an invalid outcome on ${form.id}`);
                }
            }
            status.textContent = labels[outcome];
        }

        form.addEventListener("compositionstart", () => { composing = true; }, options);
        form.addEventListener("compositionend", () => { composing = false; }, options);
        form.addEventListener("submit", (event) => {
            event.preventDefault();
            execute(1n);
        }, options);
        cancel.addEventListener("click", () => execute(2n), options);
    }
    return () => listeners.abort();
}

if (typeof document !== "undefined" && document.documentElement.dataset.ailaModule) {
    const root = document.documentElement;
    const exports = await loadAilaModule(root.dataset.ailaModule);
    const closeWindows = [];
    try {
        for (const element of root.querySelectorAll(windowSelector)) {
            closeWindows.push(attachAilaWindow(element, exports));
        }
    } catch (error) {
        for (const close of closeWindows) close();
        throw error;
    }
    const closeActions = attachAilaActions(root, exports);
    const closeThemes = attachAilaThemes(root, exports);
    const closeForms = attachAilaForms(root, exports);
    const navigation = root.dataset.ailaNavigationModule ? await import(root.dataset.ailaNavigationModule) : null;
    const closeNavigation = navigation?.attachAilaNavigation(root, exports);
    const data = root.dataset.ailaDataModule ? await import(root.dataset.ailaDataModule) : null;
    const closeData = data?.attachAilaData(root, exports);
    const mdi = root.dataset.ailaMdiModule ? await import(root.dataset.ailaMdiModule) : null;
    const mdiController = mdi?.attachAilaMdi(root, exports);
    const popups = root.dataset.ailaPopupModule ? await import(root.dataset.ailaPopupModule) : null;
    const popupController = popups?.attachAilaPopups(root, exports);
    const countries = root.dataset.ailaCountriesModule ? await import(root.dataset.ailaCountriesModule) : null;
    const closeCountries = await countries?.attachAilaCountries(root, exports, mdiController, popupController);
    window.addEventListener("pagehide", (event) => {
        if (event.persisted) return;
        for (const close of closeWindows) close();
        closeActions();
        closeThemes();
        closeForms();
        closeNavigation?.();
        closeData?.();
        closeCountries?.();
        mdiController?.close();
        popupController?.close();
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
