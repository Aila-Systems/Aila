export function attachAilaMdi(root, actions) {
    const workspace = root.querySelector("#mdi-workspace");
    const dialog = root.querySelector("#mdi-close-dialog");
    const backdrop = root.querySelector("#mdi-close-backdrop");
    const stops = Array.from(dialog.querySelectorAll("[data-mdi-close]"));
    const covered = ["body > header", "body > main", "#modeless-popup"].map((selector) => root.querySelector(selector));
    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    const focusOptions = { preventScroll: true };
    const host = root.ownerDocument.defaultView;
    const minimum = [Number(workspace.dataset.mdiMinWidth), Number(workspace.dataset.mdiMinHeight)];
    const call = (action, ...args) => Number(actions[action](...args.map(BigInt)));
    const cards = new Map(Array.from(workspace.querySelectorAll("[data-mdi-card]"), (element) => {
        const draft = element.querySelector("[data-mdi-draft]");
        const id = Number(element.dataset.mdiCard);
        const preferred = element.dataset.mdiBounds.split(" ").map(Number);
        return [id, {
            id, element, draft, preferred, initial: preferred.slice(), saved: draft.value,
            open: element.dataset.mdiState !== "closed", mode: 0,
            body: element.querySelector(".mdi-card-body"), focus: draft, scroll: [0, 0],
            opener: root.querySelector(`[data-mdi-open="${id}"]`), lifecycle: null,
        }];
    }));
    const order = Array.from(cards.values());
    let workspaceSize = [workspace.clientWidth, workspace.clientHeight];
    let gesture = null;
    let pendingClose = null;
    let priorInert = [];

    const visible = (card) => card.open && card.mode < 2;
    const active = () => order.findLast(visible);
    const available = () => !pendingClose && root.dataset.ailaModal !== "true";
    const cardOf = (element) => cards.get(Number(element.closest("[data-mdi-card]")?.dataset.mdiCard));

    function visibleBounds(card) {
        if (gesture?.card === card) return gesture.preview;
        if (card.mode === 1) return [0, 0, ...workspaceSize];
        const width = call("mdiExtent", card.preferred[2], minimum[0], workspaceSize[0]);
        const height = call("mdiExtent", card.preferred[3], minimum[1], workspaceSize[1]);
        return [call("mdiOrigin", card.preferred[0], width, workspaceSize[0]),
            call("mdiOrigin", card.preferred[1], height, workspaceSize[1]), width, height];
    }

    function paintCard(card) {
        const [x, y, width, height] = visibleBounds(card);
        card.element.style.setProperty("--mdi-x", x + "px");
        card.element.style.setProperty("--mdi-y", y + "px");
        card.element.style.setProperty("--mdi-width", width + "px");
        card.element.style.setProperty("--mdi-height", height + "px");
    }

    function paintOrder() {
        const current = active();
        order.forEach((card, index) => {
            card.element.dataset.mdiActive = String(card === current);
            card.element.dataset.mdiState = !card.open ? "closed"
                : card.mode >= 2 ? "minimized"
                : card.mode === 1 ? "maximized" : "normal";
            card.element.style.setProperty("--mdi-order", String(index + 1));
            paintCard(card);
        });
    }

    function raise(card) {
        if (active() === card) return;
        if (gesture && gesture.card !== card) endGesture();
        order.splice(order.indexOf(card), 1);
        order.push(card);
        paintOrder();
    }

    function focus(card) {
        if (!card) return;
        card.focus.focus(focusOptions);
        if (root.ownerDocument.activeElement !== card.focus) card.draft.focus(focusOptions);
    }

    function setMode(card, command) {
        if (gesture) endGesture();
        if (visible(card)) card.scroll[card.mode] = card.body.scrollTop;
        card.mode = call("mdiMode", card.mode, command);
        if (visible(card)) raise(card);
        paintOrder();
        if (visible(card)) {
            card.body.scrollTop = card.scroll[card.mode];
            focus(card);
        } else {
            const current = active();
            if (current) focus(current);
            else card.opener?.focus(focusOptions);
        }
    }

    function open(card) {
        if (!card.open) {
            card.open = true;
            card.mode = 0;
            card.preferred = card.initial.slice();
            card.scroll = [0, 0];
            card.focus = card.draft;
            for (const record of card.element.querySelectorAll("[data-mdi-record]")) {
                record.setAttribute("aria-pressed", String(record.dataset.mdiRecord === "1"));
            }
        } else if (card.mode >= 2) {
            setMode(card, 3);
            return;
        }
        raise(card);
        paintOrder();
        focus(card);
    }

    function closeCard(card) {
        card.scroll[card.mode] = card.body.scrollTop;
        card.draft.value = card.saved;
        card.open = false;
        paintOrder();
        card.lifecycle?.closed();
        const current = active();
        if (current) focus(current);
        else card.opener?.focus(focusOptions);
    }

    function paintModal(open) {
        dialog.dataset.open = String(open);
        backdrop.dataset.open = String(open);
        root.dataset.ailaMdiModal = String(open);
        if (open) {
            priorInert = covered.map((element) => element.inert);
            for (const element of covered) element.inert = true;
        } else {
            covered.forEach((element, index) => { element.inert = priorInert[index]; });
            priorInert = [];
        }
    }

    function requestClose(card) {
        if (gesture?.card === card) endGesture();
        if (!call("mdiConfirmClose", card.draft.value !== card.saved)) {
            closeCard(card);
            return;
        }
        pendingClose = card;
        paintModal(true);
        stops[2].focus(focusOptions);
    }

    function resolveClose(decision) {
        const card = pendingClose;
        if (!card) return;
        pendingClose = null;
        paintModal(false);
        if (decision === "continue") {
            card.draft.focus(focusOptions);
            return;
        }
        if (decision === "save") {
            if (card.lifecycle && !card.lifecycle.save()) {
                card.draft.focus(focusOptions);
                return;
            }
            card.saved = card.draft.value;
        }
        closeCard(card);
    }

    function preview(event) {
        const drag = gesture;
        const pointer = [Math.round(event.clientX), Math.round(event.clientY)];
        for (let axis = 0; axis < 2; axis++) {
            const args = [drag.operations[axis], drag.bounds[axis], drag.bounds[axis + 2], minimum[axis],
                workspaceSize[axis], pointer[axis], drag.start[axis]];
            drag.preview[axis] = call("mdiTrackPosition", ...args);
            drag.preview[axis + 2] = call("mdiTrackSize", ...args);
        }
        paintCard(drag.card);
    }

    function endGesture(event) {
        const drag = gesture;
        if (!drag || (event && event.pointerId !== drag.pointer)) return;
        if (event?.type === "pointerup") {
            preview(event);
            for (let axis = 0; axis < 2; axis++) {
                if (drag.preview[axis] === drag.bounds[axis] && drag.preview[axis + 2] === drag.bounds[axis + 2]) continue;
                drag.card.preferred[axis] = drag.preview[axis];
                if (drag.preview[axis + 2] !== drag.bounds[axis + 2]) drag.card.preferred[axis + 2] = drag.preview[axis + 2];
            }
        }
        gesture = null;
        if (workspace.hasPointerCapture(drag.pointer)) workspace.releasePointerCapture(drag.pointer);
        paintCard(drag.card);
    }

    workspace.addEventListener("pointerdown", (event) => {
        if (event.button !== 0 || !available() || gesture) return;
        const card = cardOf(event.target);
        if (!card || !visible(card)) return;
        raise(card);
        const handle = event.target.closest("[data-mdi-axes]");
        if (!handle || card.mode !== 0 || workspaceSize.includes(0)) return;
        const bounds = visibleBounds(card);
        gesture = {
            card, bounds, preview: bounds.slice(), pointer: event.pointerId,
            operations: handle.dataset.mdiAxes.split(" ").map(Number),
            start: [Math.round(event.clientX), Math.round(event.clientY)],
        };
        try {
            workspace.setPointerCapture(event.pointerId);
        } catch {
            endGesture();
            return;
        }
        focus(card);
        event.preventDefault();
    }, options);
    host.addEventListener("pointermove", (event) => {
        if (gesture?.pointer === event.pointerId) preview(event);
    }, options);
    for (const kind of ["pointerup", "pointercancel"]) {
        host.addEventListener(kind, endGesture, options);
    }
    workspace.addEventListener("lostpointercapture", endGesture, options);
    host.addEventListener("blur", () => endGesture(), options);
    workspace.addEventListener("focusin", (event) => {
        const card = cardOf(event.target);
        if (!available() || !card || !visible(card)) return;
        card.focus = event.target;
        raise(card);
    }, options);

    root.addEventListener("click", (event) => {
        const button = event.target.closest("button");
        if (!button) return;
        if (pendingClose) {
            if (dialog.contains(button) && button.dataset.mdiClose) resolveClose(button.dataset.mdiClose);
            return;
        }
        if (!available()) return;
        const opener = cards.get(Number(button.dataset.mdiOpen));
        if (opener) {
            open(opener);
            return;
        }
        const card = cardOf(button);
        if (!card || !visible(card)) return;
        const command = Number(button.dataset.mdiCommand);
        if (command === 4) requestClose(card);
        else if (command > 0) setMode(card, command);
        else if (button.dataset.mdiRecord) {
            for (const record of card.element.querySelectorAll("[data-mdi-record]")) {
                record.setAttribute("aria-pressed", String(record === button));
            }
        }
    }, options);
    root.addEventListener("keydown", (event) => {
        if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
        if (event.key === "Escape" && gesture) endGesture();
        else if (event.key === "Escape" && pendingClose) resolveClose("continue");
        else if (event.key === "Tab" && pendingClose) {
            const current = stops.indexOf(root.ownerDocument.activeElement);
            stops[call("cyclePopupFocus", current, stops.length, event.shiftKey)].focus(focusOptions);
        } else return;
        event.preventDefault();
        event.stopImmediatePropagation();
    }, { ...options, capture: true });

    const observer = new host.ResizeObserver(() => {
        const next = [workspace.clientWidth, workspace.clientHeight];
        if (next[0] === workspaceSize[0] && next[1] === workspaceSize[1]) return;
        if (gesture) endGesture();
        workspaceSize = next;
        paintOrder();
    });
    observer.observe(workspace);
    paintOrder();
    return Object.freeze({
        register(id, lifecycle) { cards.get(id).lifecycle = lifecycle; },
        open(id, opener) {
            if (!available()) return false;
            const card = cards.get(id);
            card.opener = opener;
            open(card);
            card.element.scrollIntoView({ block: "nearest" });
            return true;
        },
        setSaved(id, value) {
            const card = cards.get(id);
            card.saved = value;
            card.draft.value = value;
        },
        close() {
            observer.disconnect();
            if (gesture) endGesture();
            if (pendingClose) resolveClose("continue");
            listeners.abort();
        },
    });
}
