export function attachAilaData(root, exports) {
    const section = root.querySelector("#data");
    const find = (id) => section.querySelector(id);
    const document = section.ownerDocument;
    const view = document.defaultView;
    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    const viewport = find("#data-viewport");
    const table = find("#data-table");
    const rows = find("#data-rows");
    const filter = find("#data-filter");
    const sort = find("#data-sort");
    const countLabel = find("#data-count");
    const selectionLabel = find("#data-selection");
    const rowHeight = 24;
    const wireBase = 16384;
    const navigation = new Map([["ArrowDown", 1n], ["ArrowUp", 2n], ["Home", 3n], ["End", 4n]]);
    const number = new Intl.NumberFormat("ru-RU");
    let descending = 0n;
    let count = 0;
    let selected = 0;
    let frame = 0;
    let startIndex = -1;
    let endIndex = -1;

    function currentIndex() {
        return Number(exports.tableIndex(BigInt(filter.value), descending, BigInt(selected)));
    }

    function spacer(height) {
        const row = document.createElement("tr");
        row.dataset.spacer = "";
        row.setAttribute("aria-hidden", "true");
        const cell = row.insertCell();
        cell.colSpan = 4;
        cell.style.height = `${height}px`;
        return row;
    }

    function synchronizeSelection() {
        selectionLabel.textContent = selected ? `Выбрана запись №${number.format(selected)}` : "Строка не выбрана";
        const id = `sample-row-${selected}`;
        for (const row of rows.querySelectorAll("[data-row]")) {
            row.setAttribute("aria-selected", String(row.id === id));
        }
        if (document.getElementById(id)) table.setAttribute("aria-activedescendant", id);
        else table.removeAttribute("aria-activedescendant");
    }

    function render() {
        frame = 0;
        const header = table.tHead.getBoundingClientRect().height;
        const scroll = Math.round(viewport.scrollTop);
        const height = Math.max(0, Math.ceil(viewport.clientHeight - header));
        const window = Number(exports.tableWindow(BigInt(count), BigInt(scroll), BigInt(height)));
        const start = Math.floor(window / wireBase);
        const end = window % wireBase;
        if (start === startIndex && end === endIndex) return;
        startIndex = start;
        endIndex = end;
        const next = document.createDocumentFragment();
        if (start > 0) next.append(spacer(start * rowHeight));
        for (let index = start; index < end; index++) {
            const id = exports.tableRow(BigInt(filter.value), descending, BigInt(index));
            const name = number.format(id);
            const row = document.createElement("tr");
            row.id = `sample-row-${id}`;
            row.dataset.row = String(id);
            row.setAttribute("aria-rowindex", String(index + 2));
            for (const value of [name, `Запись №${name}`, exports.tableArchive(id) ? "Архив" : "Активная",
                                number.format(exports.tableAmount(id))]) {
                row.insertCell().textContent = value;
            }
            next.append(row);
        }
        if (end < count) next.append(spacer((count - end) * rowHeight));
        if (!count) {
            const empty = document.createElement("tr");
            const message = empty.insertCell();
            message.colSpan = 4;
            message.textContent = "Нет записей";
            next.append(empty);
        }
        rows.replaceChildren(next);
        synchronizeSelection();
    }

    function refresh() {
        count = Number(exports.tableCount(BigInt(filter.value)));
        countLabel.textContent = `Записей: ${number.format(count)}`;
        table.setAttribute("aria-rowcount", String(count + 1));
        sort.setAttribute("aria-pressed", String(descending !== 0n));
        sort.textContent = descending ? "Номер ↓" : "Номер ↑";
        table.tHead.rows[0].cells[0].setAttribute("aria-sort", descending ? "descending" : "ascending");
        startIndex = -1;
        viewport.scrollTop = 0;
        render();
    }

    filter.addEventListener("change", refresh, options);
    sort.addEventListener("click", () => { descending = exports.toggleDemoCommand(descending); refresh(); }, options);
    viewport.addEventListener("scroll", () => {
        if (!frame) frame = view.requestAnimationFrame(render);
    }, options);
    view.addEventListener("resize", () => {
        if (!frame) frame = view.requestAnimationFrame(render);
    }, options);
    rows.addEventListener("click", (event) => {
        const row = event.target.closest("[data-row]");
        if (row && rows.contains(row)) {
            selected = Number(row.dataset.row);
            table.focus({ preventScroll: true });
            synchronizeSelection();
        }
    }, options);
    table.addEventListener("keydown", (event) => {
        const command = navigation.get(event.key);
        if (!count || !command) return;
        const next = Number(exports.tableMove(command, BigInt(currentIndex()), BigInt(count)));
        selected = Number(exports.tableRow(BigInt(filter.value), descending, BigInt(next)));
        const visibleHeight = viewport.clientHeight - rowHeight;
        if (next * rowHeight < viewport.scrollTop) viewport.scrollTop = next * rowHeight;
        else if ((next + 1) * rowHeight > viewport.scrollTop + visibleHeight) {
            viewport.scrollTop = (next + 1) * rowHeight - visibleHeight;
        }
        if (frame) view.cancelAnimationFrame(frame);
        render();
        synchronizeSelection();
        event.preventDefault();
    }, options);

    const run = find("#data-run");
    const progress = find("#data-progress");
    const spinner = find("#data-spinner");
    const loader = find("#data-loader");
    const status = find("#data-status");
    let timer = 0;
    let state = 0n;

    function showOperation() {
        const busy = state !== 0n && state < 100n;
        run.disabled = busy;
        spinner.hidden = !busy;
        loader.hidden = state >= 0n;
        if (state < 0n) {
            progress.removeAttribute("value");
            status.textContent = "Подготовка";
        } else {
            progress.value = Number(state);
            status.textContent = state === 100n ? "Операция завершена" : `Выполнено ${state}%`;
        }
    }

    function tick() {
        state = exports.operationProgress(state, 0n);
        showOperation();
        if (state < 100n) timer = view.setTimeout(tick, 80);
    }

    run.addEventListener("click", () => {
        if (state !== 0n && state < 100n) return;
        state = exports.operationProgress(state, 1n);
        showOperation();
        timer = view.setTimeout(tick, 320);
    }, options);
    root.dataset.ailaDataReady = "";
    refresh();
    return () => {
        listeners.abort();
        if (frame) view.cancelAnimationFrame(frame);
        view.clearTimeout(timer);
        delete root.dataset.ailaDataReady;
    };
}
