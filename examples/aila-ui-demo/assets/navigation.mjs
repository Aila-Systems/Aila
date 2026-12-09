const toggle = (element, attribute, value) => element.setAttribute(attribute, String(value));
const choiceId = (element) => Number(element.dataset.choiceId);
const selected = (rows) => rows.find((row) => row.getAttribute("aria-selected") === "true");
const arrows = new Map([
    ["ArrowUp", [-1, 0]], ["ArrowDown", [1, 0]],
    ["ArrowLeft", [-1, 1]], ["ArrowRight", [1, 1]],
]);

function selectRow(rows, row, focus) {
    for (const candidate of rows) {
        toggle(candidate, "aria-selected", candidate === row);
        if (focus) candidate.tabIndex = candidate === row ? 0 : -1;
    }
    if (focus) row.focus({ preventScroll: true });
}

function nextChoice(action, rows, current, direction, wrap) {
    const mask = rows.reduce((bits, row) => bits + (row.disabled ? 0 : 2 ** (choiceId(row) / 10 - 1)), 0);
    const id = Number(action(BigInt(mask), BigInt(choiceId(current)), BigInt(direction), BigInt(wrap)));
    return rows.find((row) => choiceId(row) === id);
}

export function attachAilaNavigation(root, actions) {
    const section = root.querySelector("[data-aila-navigation]");
    if (!section) return () => {};
    const listener = new AbortController();
    const options = { signal: listener.signal };
    const get = (id) => section.querySelector(`#${id}`);
    const choices = (parent) => [...parent.querySelectorAll("[data-choice-id]")];
    const list = choices(get("nav-list"));
    const tabs = choices(section.querySelector('[role="tablist"]'));
    const tree = choices(section.querySelector('[role="tree"]'));
    const parent = tree.find((row) => row.hasAttribute("aria-expanded"));
    const listGroups = [list, tabs, tree];
    const pickers = ["nav-combo", "nav-drop"].map((id) => {
        const trigger = get(id);
        const panel = get(trigger.getAttribute("aria-controls"));
        const externalToggle = get(`${id}-open`);
        if (externalToggle) externalToggle.tabIndex = -1;
        const rows = choices(panel);
        for (const row of rows) row.tabIndex = -1;
        return { trigger, externalToggle, panel, rows, pending: selected(rows) };
    });
    const menuButton = get("nav-menu");
    const menuPanel = get("nav-menu-panel");
    const subMenu = get("nav-menu-submenu");
    const more = get("nav-menu-more");
    const check = get("nav-menu-checked");
    const menuRows = new Map([...menuPanel.querySelectorAll("[data-menu-id]")].map((row) => {
        row.tabIndex = -1;
        return [Number(row.dataset.menuId), row];
    }));
    const result = get("nav-result");
    const messages = JSON.parse(result.dataset.menuResults);
    let active = null;

    for (const rows of listGroups) {
        const initial = selected(rows);
        for (const row of rows) row.tabIndex = row === initial ? 0 : -1;
    }

    function setSubmenu(open) {
        toggle(more, "aria-expanded", open);
        subMenu.dataset.open = String(open);
    }

    function paintPicker(picker, open) {
        toggle(picker.trigger, "aria-expanded", open);
        picker.panel.dataset.open = String(open);
        if (open) picker.trigger.setAttribute("aria-activedescendant", picker.pending.id);
        else picker.trigger.removeAttribute("aria-activedescendant");
        for (const row of picker.rows) row.dataset.highlight = String(open && row === picker.pending);
    }

    function dismiss(restore) {
        if (!active) return false;
        const trigger = active.trigger;
        if (active.panel === menuPanel) {
            toggle(menuButton, "aria-expanded", false);
            menuPanel.dataset.open = "false";
            setSubmenu(false);
        } else paintPicker(active, false);
        active = null;
        if (restore) trigger.focus({ preventScroll: true });
        return true;
    }

    function openPicker(picker) {
        dismiss(false);
        active = picker;
        picker.pending = selected(picker.rows);
        paintPicker(picker, true);
        picker.trigger.focus({ preventScroll: true });
    }

    function submitPicker(picker, row) {
        if (active !== picker || row.disabled) return;
        selectRow(picker.rows, row, false);
        const label = row.textContent.trim();
        if (picker.externalToggle) picker.trigger.value = label;
        else picker.trigger.textContent = label;
        dismiss(true);
    }

    function expand(expanded) {
        toggle(parent, "aria-expanded", expanded);
        for (const child of tree.filter((row) => row.getAttribute("aria-level") === "2")) {
            child.dataset.open = String(expanded);
        }
    }

    function activateRow(rows, row) {
        selectRow(rows, row, true);
        if (rows === tabs) {
            for (const tab of tabs) get(tab.getAttribute("aria-controls")).dataset.open = String(tab === row);
        } else if (row === parent) expand(parent.getAttribute("aria-expanded") !== "true");
    }

    function executeMenu(row) {
        if (row === more) {
            const opening = subMenu.dataset.open !== "true";
            setSubmenu(opening);
            (opening ? menuRows.get(40) : more).focus({ preventScroll: true });
            return;
        }
        const state = Number(actions.executeMenu(BigInt(row.dataset.menuId), BigInt(check.getAttribute("aria-checked") === "true")));
        if (!state) return;
        if (state === 2 || state === 3) toggle(check, "aria-checked", state === 2);
        result.textContent = messages[state];
        dismiss(true);
    }

    root.addEventListener("click", (event) => {
        const row = event.target.closest("button");
        const picker = pickers.find(({ trigger, externalToggle, rows }) =>
            row && (row === trigger || row === externalToggle || rows.includes(row)));
        if (picker) {
            if (picker.rows.includes(row)) submitPicker(picker, row);
            else if (active === picker) dismiss(true);
            else openPicker(picker);
            return;
        }
        if (row === menuButton) {
            if (active?.panel === menuPanel) dismiss(true);
            else {
                dismiss(false);
                active = { trigger: menuButton, panel: menuPanel };
                toggle(menuButton, "aria-expanded", true);
                menuPanel.dataset.open = "true";
                menuRows.get(10).focus({ preventScroll: true });
            }
            return;
        }
        if (row && active?.panel === menuPanel && menuPanel.contains(row)) {
            if (row.dataset.menuId) executeMenu(row);
            return;
        }
        dismiss(false);
        const rows = listGroups.find((group) => group.includes(row));
        if (rows && !row.disabled) activateRow(rows, row);
    }, options);

    root.addEventListener("keydown", (event) => {
        if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
        const { target, key } = event;
        if (key === "Escape" && dismiss(true)) event.preventDefault();
        if (key === "Tab") dismiss(true);
        const move = arrows.get(key);
        const picker = pickers.find(({ trigger }) => trigger === target);
        if (picker && (key === "Enter" || key === " ") && active === picker && (!picker.externalToggle || key === "Enter")) {
            event.preventDefault();
            submitPicker(picker, picker.pending);
            return;
        }
        if (!move) return;
        const [direction, horizontal] = move;
        if (picker && (!horizontal || !picker.externalToggle)) {
            event.preventDefault();
            if (active !== picker) { openPicker(picker); return; }
            picker.pending = nextChoice(actions.navigateChoice, picker.rows, picker.pending, direction, 1) ?? picker.pending;
            paintPicker(picker, true);
        } else if (active?.panel === menuPanel && target.dataset.menuId) {
            event.preventDefault();
            const id = Number(target.dataset.menuId);
            const next = Number(actions.navigateMenu(BigInt(id), BigInt(direction), BigInt(horizontal)));
            if (next === 40) setSubmenu(true);
            if (id === 40 && next === 30) setSubmenu(false);
            menuRows.get(next)?.focus({ preventScroll: true });
        } else if (tree.includes(target)) {
            event.preventDefault();
            const expanded = parent.getAttribute("aria-expanded") === "true";
            const next = Number(actions.navigateTree(BigInt(choiceId(target)), BigInt(expanded), BigInt(direction), BigInt(horizontal)));
            if (next < 0) expand(next === -1);
            const row = tree.find((entry) => choiceId(entry) === next);
            if (row) {
                for (const entry of tree) entry.tabIndex = entry === row ? 0 : -1;
                row.focus({ preventScroll: true });
            }
        } else if (tabs.includes(target) || list.includes(target)) {
            event.preventDefault();
            const rows = tabs.includes(target) ? tabs : list;
            const next = nextChoice(actions.navigateChoice, rows, target, direction, Number(rows === tabs));
            if (next) activateRow(rows, next);
        }
    }, options);

    return () => listener.abort();
}
