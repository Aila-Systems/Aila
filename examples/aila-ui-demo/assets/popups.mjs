export function attachAilaPopups(root, actions) {
    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    const find = (selector) => root.querySelector(selector);
    const modeless = find("#modeless-popup");
    const modal = find("#modal-popup");
    const backdrop = find("#popup-backdrop");
    const background = [find("body > header"), find("body > main"), modeless];
    const output = find("#popup-result");
    const results = JSON.parse(output.dataset.popupResults);
    const focusOptions = { preventScroll: true };
    const stops = (popup) => [...popup.querySelectorAll("[data-popup-stop]:enabled")];
    let state = 0;
    let modelessOpener = null;
    let modalOpener = null;

    function render() {
        const modalOpen = state >= 2;
        modeless.dataset.open = String(state % 2 !== 0);
        modal.dataset.open = String(modalOpen);
        backdrop.dataset.open = String(modalOpen);
        root.dataset.ailaModal = String(modalOpen);
        for (const element of background) element.inert = modalOpen;
    }

    function run(action, opener) {
        const next = Number(actions.transitionPopup(BigInt(state), BigInt(action)));
        if (next === state) return false;
        const wasModal = state >= 2;
        const outcome = Number(actions.popupOutcome(BigInt(state), BigInt(action)));
        const focused = root.ownerDocument.activeElement;
        state = next;
        render();
        if (outcome) output.textContent = results[outcome];
        if (action === 1) {
            modelessOpener = opener;
            (stops(modeless)[0] ?? modeless).focus(focusOptions);
        } else if (action === 2) {
            modalOpener = opener;
            (stops(modal)[0] ?? modal).focus(focusOptions);
        } else if (wasModal) {
            modalOpener?.focus(focusOptions);
            modalOpener = null;
        } else {
            if (modeless.contains(focused) || focused === root.ownerDocument.body) modelessOpener?.focus(focusOptions);
            modelessOpener = null;
        }
        root.dispatchEvent(new CustomEvent("aila:popup-transition", { detail: { state, action } }));
        return true;
    }

    root.addEventListener("click", (event) => {
        const button = event.target.closest("button[data-popup-action]");
        if (!button || button.disabled || root.dataset.ailaMdiModal === "true") return;
        if (state >= 2 && !modal.contains(button)) return;
        if (state % 2 === 0 && modeless.contains(button)) return;
        if (state < 2 && modal.contains(button)) return;
        run(Number(button.dataset.popupAction), button);
    }, options);

    root.addEventListener("keydown", (event) => {
        if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
        if (event.key === "Escape") {
            if (state < 2 && find('#navigation [aria-expanded="true"][aria-controls], #nav-menu[aria-expanded="true"]')) return;
            if (!run(6, null)) return;
        } else if (event.key === "Tab" && state >= 2) {
            const targets = stops(modal);
            const current = targets.indexOf(root.ownerDocument.activeElement);
            const next = Number(actions.cyclePopupFocus(BigInt(current), BigInt(targets.length), BigInt(event.shiftKey)));
            (targets[next] ?? modal).focus(focusOptions);
        } else return;
        event.preventDefault();
        event.stopImmediatePropagation();
    }, { ...options, capture: true });

    return Object.freeze({
        show(action, opener) {
            if (root.dataset.ailaMdiModal === "true") return false;
            if (action === 1 && state === 1) {
                modelessOpener = opener;
                (stops(modeless)[0] ?? modeless).focus(focusOptions);
                return true;
            }
            return run(action, opener);
        },
        close() {
            listeners.abort();
            state = 0;
            render();
        },
    });
}
