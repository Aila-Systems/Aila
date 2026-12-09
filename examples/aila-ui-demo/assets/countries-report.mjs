export function createCountryReport(template, directory, query, actions, owner = document) {
    const source = new DOMParser().parseFromString(template, "text/html");
    const report = owner.importNode(source.getElementById("country-report"), true);
    const find = (id) => report.querySelector(`#${id}`);
    const rows = find("country-report-rows");
    const filtered = directory.filter(query);
    find("country-report-count").textContent = `Стран: ${filtered.length}`;
    if (query.length) find("country-report-filter").textContent = `Фильтр: ${query}`;

    for (const country of filtered) {
        const row = rows.insertRow();
        row.dataset.countryId = String(country.id);
        for (const value of [country.iso, country.name, country.region]) row.insertCell().textContent = value;
    }
    if (!filtered.length) {
        const cell = rows.insertRow().insertCell();
        cell.colSpan = 3;
        cell.textContent = "Нет записей";
    }

    const choices = [...report.querySelectorAll("button[data-report-zoom]")];
    const listeners = new AbortController();
    report.addEventListener("click", (event) => {
        const button = event.target.closest("button[data-report-zoom]");
        if (!choices.includes(button)) return;
        const value = Number(button.dataset.reportZoom);
        if (!Number.isSafeInteger(value)) return;
        const zoom = actions.countryReportZoom(BigInt(value));
        if (zoom === 0n) return;
        report.dataset.zoom = String(zoom);
        for (const choice of choices) choice.setAttribute("aria-pressed", String(choice === button));
    }, { signal: listeners.signal });

    return { element: report, close() { listeners.abort(); report.remove(); } };
}
