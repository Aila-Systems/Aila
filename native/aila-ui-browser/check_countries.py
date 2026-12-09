import json


def check_countries(page):
    def value(selector, prop):
        return f"document.querySelector({json.dumps(selector)}).{prop}"

    def click(selector):
        page.evaluate(f"document.querySelector({json.dumps(selector)}).scrollIntoView({{block: 'center'}})")
        page.click(selector)

    def enter(selector, text):
        click(selector)
        page.key("a", "KeyA", 65, modifiers=2)
        if text:
            page.call("Input.insertText", text=text)
        else:
            page.key("Backspace", "Backspace", 8)

    first = "#mdi-card-country-first"
    second = "#mdi-card-country-second"
    draft = first + " [data-mdi-draft]"
    counts = "document.querySelectorAll('#country-list tr').length"
    original = page.evaluate(value("#mdi-draft-north", "value"))

    page.expect(16, counts)
    enter("#country-filter", "ЯПО")
    page.expect(1, counts)
    click('[data-country-open="3"]')
    page.expect("Япония", value(draft, "value"))
    enter("#country-filter", "канада")
    page.expect(1, counts)
    click('[data-country-open="4"]')
    page.expect("Канада", value(second + " [data-mdi-draft]", "value"))
    page.expect(original, value("#mdi-draft-north", "value"))
    page.expect("normal", value(first, "dataset.mdiState"))
    page.expect("normal", value(second, "dataset.mdiState"))

    enter(draft, "Япония <демо> & тест")
    click(first + " [data-country-preview]")
    page.expect("Япония <демо> & тест · JP · Азия", value("#modeless-description", "textContent"))
    page.expect(False, value("body > main", "inert"))
    click("#popup-open-modal")
    page.expect(True, value("body > main", "inert"))
    click("#cancel-modal")
    page.expect("true", value("#modeless-popup", "dataset.open"))
    page.expect("false", value("#country-notification", "dataset.open"))
    click("#close-modeless")

    enter(draft, " ")
    click(first + " [data-country-save]")
    click("#confirm-modal")
    page.expect("true", value("#modal-popup", "dataset.open"))
    page.expect("Введите название страны длиной до 64 символов.", value("#modal-description", "textContent"))
    page.key("Escape", "Escape", 27)
    page.expect("false", value("#modal-popup", "dataset.open"))
    page.expect(" ", value(draft, "value"))

    page.evaluate("""(() => {
        window.countryMessages = [];
        const toast = document.querySelector('#country-notification');
        new MutationObserver(() => window.countryMessages.push(toast.textContent)).observe(toast, {childList:true});
    })()""")
    enter(draft, "Япония <демо> & тест")
    click(first + " [data-country-save]")
    click("#confirm-modal")
    page.expect("Сохранено: Япония <демо> & тест", value("#country-notification", "textContent"))
    page.expect(["Сохранено: Япония <демо> & тест"], "window.countryMessages")
    page.expect("Япония <демо> & тест", value(first + " .mdi-grip", "textContent"))
    page.expect("Канада", value(second + " [data-mdi-draft]", "value"))
    click(first + " [data-country-save]")
    click("#confirm-modal")
    page.expect(["Сохранено: Япония <демо> & тест"], "window.countryMessages")

    enter("#country-filter", "")
    click("#country-open-report")
    page.expect("Стран: 16", value("#country-report-count", "textContent"))
    page.expect("Япония <демо> & тест", value('#country-report-rows [data-country-id="3"] td:nth-child(2)', "textContent"))
    row_height = value("#country-report-rows tr", "getBoundingClientRect().height")
    heights = [page.evaluate(row_height)]
    for zoom in (125, 150):
        click(f"#country-report-zoom-{zoom}")
        page.expect(str(zoom), value("#country-report", "dataset.zoom"))
        heights.append(page.evaluate(row_height))
    if not heights[0] < heights[1] < heights[2]:
        raise RuntimeError(f"Report rows did not grow: {heights}")
    viewport = "document.querySelector('#country-report-scroll')"
    page.evaluate(viewport + ".scrollTop = 90")
    page.expect(90, viewport + ".scrollTop")
    click("#close-modeless")
    page.expect(None, "document.querySelector('#country-report')")
    print("PASS Aila UI offline country filter, two MDI drafts, modeless and modal validation, single notification and report zoom/scroll")
