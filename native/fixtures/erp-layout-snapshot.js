(() => {
    const selectors = [
        ".topbar", "nav", "nav button", "#workbench", "#portal-workspace",
        ".portal-document-body", ".manager-page", ".manager-editor-page", ".vehicle-editor",
        ".w2ui-grid", ".w2ui-grid-header", ".w2ui-grid-columns", ".w2ui-grid-records",
        ".w2ui-grid-records tr[recid]", ".w2ui-grid-records tr[recid] td",
        ".w2ui-form", ".w2ui-tabs", ".w2ui-page", ".w2ui-field input", ".w2ui-buttons",
    ];
    const selected = new Map([
        [document.documentElement, "html"],
        [document.body, "body"],
    ]);
    for (const selector of selectors) {
        const matches = [...document.querySelectorAll(selector)].filter(element => element.getClientRects().length > 0);
        matches.slice(0, 3).forEach((element, index) => {
            if (!selected.has(element)) selected.set(element, selector + " [" + index + "]");
        });
    }

    const clone = document.documentElement.cloneNode(true);
    const copies = [clone, ...clone.querySelectorAll("*")];
    const nodes = [];
    [document.documentElement, ...document.documentElement.querySelectorAll("*")].forEach((element, index) => {
        if (!selected.has(element) && element.scrollLeft === 0 && element.scrollTop === 0) return;
        const id = "ref-" + nodes.length;
        copies[index].setAttribute("data-aila-layout-reference", id);
        const box = element.getBoundingClientRect();
        nodes.push({
            id,
            label: selected.get(element) ?? (element.id || element.localName),
            rect: [box.x, box.y, box.width, box.height],
            scroll: [element.scrollLeft, element.scrollTop],
        });
    });

    const styles = [...document.styleSheets].flatMap(sheet => {
        if (sheet.disabled) return [];
        const rules = [...sheet.cssRules].map(rule => rule.cssText).join("\n");
        const media = sheet.media.mediaText;
        const css = media ? "@media " + media + " {\n" + rules + "\n}" : rules;
        return [css];
    });

    return JSON.stringify({
        markup: "<!doctype html>\n" + clone.outerHTML,
        styles,
        viewport: [window.innerWidth, window.innerHeight],
        viewportScroll: [window.scrollX, window.scrollY],
        nodes,
    });
})()
