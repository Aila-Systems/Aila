def check_popups(page):
    def attribute(node, name):
        return f"document.getElementById('{node}').getAttribute('{name}')"

    active = "document.activeElement.id"
    status = "document.getElementById('popup-result').textContent"
    name = "document.getElementById('draft-a-name')"
    page.evaluate("document.getElementById('windows').scrollIntoView()")
    page.click("#open-modeless")
    page.expect("true", attribute("modeless-popup", "data-open"))
    page.expect("popup-open-modal", active)
    page.expect("Просмотр открыт", "document.querySelector('#modeless-popup [role=status]').textContent")
    page.expect([189, 255], """
        (() => {
            const canvas = document.createElement('canvas').getContext('2d');
            function alpha(selector) {
                canvas.clearRect(0, 0, 1, 1);
                canvas.fillStyle = getComputedStyle(document.querySelector(selector)).backgroundColor;
                canvas.fillRect(0, 0, 1, 1);
                return canvas.getImageData(0, 0, 1, 1).data[3];
            }
            return [alpha('#modeless-popup'), alpha('#modeless-popup .aila-popup-body')];
        })()
    """)
    page.evaluate(f"{name}.scrollIntoView({{block: 'center'}}); {name}.focus(); {name}.select()")
    page.expect("draft-a-name", active)
    page.call("Input.insertText", text="Черновик попапа")
    page.expect("Черновик попапа", f"{name}.value")

    page.click("#popup-open-modal")
    page.expect("true", attribute("modeless-popup", "data-open"))
    page.expect("true", attribute("modal-popup", "data-open"))
    page.expect("rgb(128, 91, 165)", "getComputedStyle(document.getElementById('modal-title')).backgroundColor")
    page.expect("confirm-modal", active)
    page.evaluate(f"{name}.focus()")
    page.expect("confirm-modal", active)
    page.call("Input.insertText", text="Блокировка")
    page.expect("Черновик попапа", f"{name}.value")
    page.expect("modal-popup", """
        (() => {
            const first = document.getElementById('modeless-popup').getBoundingClientRect();
            const second = document.getElementById('modal-popup').getBoundingClientRect();
            const x = (Math.max(first.left, second.left) + Math.min(first.right, second.right)) / 2;
            const y = (Math.max(first.top, second.top) + Math.min(first.bottom, second.bottom)) / 2;
            return document.elementFromPoint(x, y)?.closest('[role=dialog]')?.id;
        })()
    """)
    page.key("Tab", "Tab", 9, modifiers=8)
    page.expect("macos", "document.activeElement.dataset.ailaThemeId")
    page.key("Tab", "Tab", 9)
    page.expect("confirm-modal", active)
    page.key("Tab", "Tab", 9)
    page.expect("cancel-modal", active)
    panel_color = "getComputedStyle(document.getElementById('modal-popup')).backgroundColor"
    before = page.evaluate(panel_color)
    page.click('#popup-theme-picker [data-aila-theme-id="w10-dark"]')
    page.expect("w10-dark", "document.documentElement.dataset.ailaTheme")
    assert page.evaluate(panel_color) != before
    page.expect("true", "document.querySelector('#theme-picker [data-aila-theme-id=w10-dark]').getAttribute('aria-pressed')")
    page.expect("cancel-modal", active)
    page.click('#popup-theme-picker [data-aila-theme-id="w7"]')
    page.expect(before, panel_color)
    page.click("#confirm-modal")
    page.expect("Подтверждено", status)
    page.expect("popup-open-modal", active)
    page.expect("Черновик попапа", f"{name}.value")

    page.click("#popup-open-modal")
    page.key("Escape", "Escape", 27)
    page.expect("Отменено", status)
    page.expect("popup-open-modal", active)
    page.key("Escape", "Escape", 27)
    page.expect("false", attribute("modeless-popup", "data-open"))
    page.expect("open-modeless", active)

    page.evaluate("document.getElementById('windows').scrollIntoView()")
    page.click("#open-modal")
    page.click("#cancel-modal")
    page.expect("Отменено", status)
    page.expect("open-modal", active)
    print("PASS Aila browser popups: modeless input, modal focus and overlap, frames, status and live theme")
