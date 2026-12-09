import { createCountryDirectory } from "/aila-countries.mjs";
import { createCountryReport } from "/aila-countries-report.mjs";

async function load(path) {
    const response = await fetch(path);
    if (!response.ok) throw new Error(`Country asset ${path}: ${response.status}`);
    return response;
}

export async function attachAilaCountries(root, actions, mdi, popups) {
    const [seed, template] = await Promise.all([
        load("/countries.json").then((response) => response.json()),
        load("/countries-report.html").then((response) => response.text()),
    ]);
    const document = root.ownerDocument;
    const host = document.defaultView;
    const find = (selector) => root.querySelector(selector);
    const directory = createCountryDirectory(seed, actions);
    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    const filter = find("#country-filter");
    const list = find("#country-list");
    const empty = find("#country-empty");
    const listStatus = find("#country-list-status");
    const notification = find("#country-notification");
    const modeless = find("#modeless-popup");
    const description = find("#modeless-description");
    const modelessTitle = find("#modeless-title");
    const modalTitle = find("#modal-title");
    const modalDescription = find("#modal-description");
    const reportHost = find("#country-report-host");
    const previewSave = find("#popup-open-modal");
    const slots = [3, 4].map((id) => {
        const element = find(`[data-mdi-card="${id}"]`);
        return {
            id, element, row: null,
            input: element.querySelector("[data-mdi-draft]"),
            title: element.querySelector(".mdi-grip"),
            output: element.querySelector("[data-country-card-output]"),
            opener: find(`[data-mdi-open="${id}"]`),
        };
    });
    let preview = null;
    let pending = null;
    let report = null;
    let notificationTimer = 0;

    function renderList() {
        const rows = directory.filter(filter.value);
        const fragment = document.createDocumentFragment();
        for (const { id, name, iso, region } of rows) {
            const tr = document.createElement("tr");
            const cell = tr.insertCell();
            const button = document.createElement("button");
            button.type = "button";
            button.className = "aila-button";
            button.dataset.countryOpen = String(id);
            button.textContent = name;
            cell.append(button);
            tr.insertCell().textContent = iso;
            tr.insertCell().textContent = region;
            fragment.append(tr);
        }
        list.replaceChildren(fragment);
        empty.dataset.open = String(rows.length === 0);
    }

    function nameSlot(slot, row) {
        slot.row = row;
        slot.title.textContent = row.name;
        slot.opener.textContent = row.name;
        slot.opener.dataset.open = "true";
        slot.element.dataset.countryId = String(row.id);
        mdi.setSaved(slot.id, row.name);
    }

    function release(slot) {
        slot.row = null;
        slot.opener.dataset.open = "false";
        slot.output.textContent = "";
        delete slot.element.dataset.countryId;
        if (preview === slot) popups.show(3, null);
    }

    function notify(row) {
        host.clearTimeout(notificationTimer);
        notification.textContent = `Сохранено: ${row.name}`;
        notification.dataset.open = "true";
        notificationTimer = host.setTimeout(() => { notification.dataset.open = "false"; }, 4000);
    }

    function save(slot) {
        const current = slot.row;
        const { outcome, row } = directory.save({ id: current.id, revision: current.revision, value: slot.input.value }, true);
        if (outcome === "saved" || outcome === "unchanged") {
            nameSlot(slot, row);
            slot.output.textContent = "";
            if (preview === slot) description.textContent = `${row.name} · ${row.iso} · ${row.region}`;
            if (outcome === "saved") { renderList(); notify(row); }
            return true;
        }
        slot.output.textContent = outcome === "invalid" ? "Введите название страны длиной до 64 символов." : "Откройте актуальную карточку страны.";
        return false;
    }

    function open(id) {
        const row = directory.find(id);
        if (!row) return;
        const existing = slots.find((slot) => slot.row?.id === id);
        const slot = existing ?? slots.find((slot) => slot.row === null);
        if (!slot) { listStatus.textContent = "Закройте одну из двух открытых карточек стран."; return; }
        listStatus.textContent = "";
        if (!existing) nameSlot(slot, row);
        if (!mdi.open(slot.id, filter) && !existing) release(slot);
    }

    function resetModeless() {
        report?.close();
        report = null;
        preview = null;
        delete modeless.dataset.countryMode;
        previewSave.disabled = false;
        modelessTitle.textContent = "Просмотр";
        description.textContent = "Поля основной формы доступны.";
    }

    function showPreview(slot, opener) {
        resetModeless();
        preview = slot;
        modeless.dataset.countryMode = "preview";
        modelessTitle.textContent = "Просмотр карточки";
        description.textContent = `${slot.input.value} · ${slot.row.iso} · ${slot.row.region}`;
        if (!popups.show(1, opener)) resetModeless();
    }

    function showReport(opener) {
        resetModeless();
        modeless.dataset.countryMode = "report";
        previewSave.disabled = true;
        modelessTitle.textContent = "Отчёт по странам";
        report = createCountryReport(template, directory, filter.value, actions, document);
        reportHost.append(report.element);
        if (!popups.show(1, opener)) resetModeless();
    }

    function resetModal() {
        pending = null;
        modalTitle.textContent = "Подтверждение";
        modalDescription.textContent = "Подтвердить действие?";
    }

    function showSave(slot, opener) {
        pending = slot;
        modalTitle.textContent = "Сохранение страны";
        modalDescription.textContent = `Сохранить изменения для «${slot.row.name}»?`;
        if (!popups.show(2, opener)) resetModal();
    }

    for (const slot of slots) {
        mdi.register(slot.id, { save: () => save(slot), closed: () => release(slot) });
    }
    filter.addEventListener("input", (event) => {
        if (!event.isComposing) { listStatus.textContent = ""; renderList(); }
    }, options);
    filter.addEventListener("compositionend", renderList, options);
    root.addEventListener("aila:popup-transition", ({ detail: { state } }) => {
        if (state < 2 && pending) resetModal();
        if (state % 2 === 0 && (preview || report)) resetModeless();
    }, options);
    root.addEventListener("click", (event) => {
        const button = event.target.closest("button");
        if (!button) return;
        if (pending && button.id === "confirm-modal") {
            if (!save(pending)) {
                modalDescription.textContent = pending.output.textContent;
                event.stopImmediatePropagation();
            }
            return;
        }
        if (preview && button === previewSave) {
            showSave(preview, button);
            event.stopImmediatePropagation();
            return;
        }
        if (button.dataset.countryOpen !== undefined) open(Number(button.dataset.countryOpen));
        else if (button.id === "country-open-report") showReport(button);
        else if (button.hasAttribute("data-country-preview") || button.hasAttribute("data-country-save")) {
            const element = button.closest("[data-mdi-card]");
            const slot = slots.find((entry) => entry.element === element && entry.row);
            if (slot && button.hasAttribute("data-country-preview")) showPreview(slot, button);
            else if (slot) showSave(slot, button);
        }
    }, { ...options, capture: true });

    renderList();
    return () => {
        listeners.abort();
        host.clearTimeout(notificationTimer);
        resetModeless();
        resetModal();
    };
}
