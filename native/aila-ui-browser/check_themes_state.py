import json


WORKSPACE_STATE = """
    (() => {
        const byId = id => document.getElementById(id);
        const field = id => {
            const input = byId(id);
            return [input.value, input.selectionStart, input.selectionEnd, input.selectionDirection];
        };
        const cards = ['north', 'east'].map(name => {
            const card = byId('mdi-card-' + name);
            const style = getComputedStyle(card);
            return [card.dataset.mdiState, card.dataset.mdiActive, style.zIndex,
                style.left, style.top, style.width, style.height,
                byId('mdi-body-' + name).scrollTop,
                card.querySelector('[data-mdi-record][aria-pressed=true]').dataset.mdiRecord,
                field('mdi-draft-' + name)];
        });
        return [field('draft-a-name'), byId('draft-b-name').getAttribute('aria-invalid'),
            byId('draft-b-status').textContent, byId('disabled-command').disabled, cards];
    })()
"""

POPUP_STACK = """
    (() => {
        const first = document.getElementById('modeless-popup').getBoundingClientRect();
        const second = document.getElementById('modal-popup').getBoundingClientRect();
        const x = (Math.max(first.left, second.left) + Math.min(first.right, second.right)) / 2;
        const y = (Math.max(first.top, second.top) + Math.min(first.bottom, second.bottom)) / 2;
        return document.elementFromPoint(x, y)?.closest('[role=dialog]')?.id;
    })()
"""

POPUP_ANCHORS = """
    [...document.querySelectorAll('#modeless-popup, #modal-popup')]
        .filter(popup => popup.dataset.open === 'true')
        .map(popup => {
            const box = popup.getBoundingClientRect();
            return [box.top, window.innerWidth - box.right, box.width];
        })
"""

CATALOG_STYLES = """
    (() => {
        const styles = [
            ['html', ['backgroundColor', 'color']],
            ['#draft-b-name', ['backgroundColor', 'borderTopColor', 'color']],
            ['#disabled-command', ['backgroundColor', 'color', 'opacity']],
            ['#data-number', ['backgroundColor', 'color']],
            ['#nav-list-10', ['backgroundColor', 'color']],
            ['#mdi-card-north', ['backgroundColor', 'borderTopColor']],
            ['#modeless-popup', ['backgroundColor', 'color']],
            ['#confirm-modal', ['backgroundColor', 'outlineColor', 'color']],
            ['#modal-popup', ['backgroundColor', 'color']],
        ];
        return styles.map(([selector, properties]) => {
            const style = getComputedStyle(document.querySelector(selector));
            return properties.map(property => style[property]);
        });
    })()
"""


def click_visible(page, selector):
    page.evaluate(
        f"document.querySelector({json.dumps(selector)}).scrollIntoView({{block: 'nearest'}})"
    )
    page.click(selector)


def set_draft(page, node, value):
    element = f"document.getElementById({json.dumps(node)})"
    page.evaluate(f"{element}.focus(); {element}.select()")
    if value:
        page.call("Input.insertText", text=value)
        page.evaluate(f"{element}.setSelectionRange(2, 6, 'backward')")
    else:
        page.key("Backspace", "Backspace", 8)
    page.expect(value, f"{element}.value")


def cycle(page, picker, focus, state, modal):
    choices = page.evaluate(f"""
        [...document.querySelectorAll("#{picker} [data-aila-theme-id]")]
            .map(button => button.dataset.ailaThemeId)
    """)
    assert len(set(choices)) == 11, choices
    expected_open = "true" if modal else "false"
    styles = {}
    anchors = page.evaluate(POPUP_ANCHORS)
    for theme in [*choices, "w7"]:
        selector = f'#{picker} [data-aila-theme-id="{theme}"]'
        click_visible(page, selector)
        page.expect(theme, "document.documentElement.dataset.ailaTheme")
        for menu in ("theme-picker", "popup-theme-picker"):
            page.expect("true", f"""
                document.querySelector('#{menu} [data-aila-theme-id="{theme}"]').getAttribute('aria-pressed')
            """)
        page.expect(focus, "document.activeElement.id")
        page.expect("true", "document.getElementById('modeless-popup').dataset.open")
        page.expect(expected_open, "document.getElementById('modal-popup').dataset.open")
        if modal:
            page.expect("modal-popup", POPUP_STACK)
        page.expect(anchors, POPUP_ANCHORS)
        page.expect(state, WORKSPACE_STATE)
        current = page.evaluate(CATALOG_STYLES)
        if theme in styles:
            assert current == styles[theme], (theme, current, styles[theme])
        styles[theme] = current
    assert len({json.dumps(value) for value in styles.values()}) == len(choices), styles
    w7, dark = styles["w7"], styles["w10-dark"]
    assert all(a != b for a, b in zip(w7, dark)), (w7, dark)


def check_theme_state(page):
    click_visible(page, "#open-modeless")
    page.expect("true", "document.getElementById('modeless-popup').dataset.open")
    set_draft(page, "draft-a-name", "Открытый черновик")
    set_draft(page, "draft-b-name", "")
    click_visible(page, "#draft-b-save")
    page.expect("Укажите название", "document.getElementById('draft-b-status').textContent")
    click_visible(page, "#mdi-draft-north")
    set_draft(page, "mdi-draft-north", "Несохранённая заявка")
    page.evaluate("document.getElementById('mdi-body-north').scrollTop = 42")
    assert page.evaluate("document.getElementById('mdi-body-north').scrollTop") > 0
    state = page.evaluate(WORKSPACE_STATE)
    listeners = page.call("Memory.getDOMCounters")["jsEventListeners"]
    cycle(page, "theme-picker", "mdi-draft-north", state, modal=False)
    page.click("#popup-open-modal")
    page.key("Tab", "Tab", 9)
    page.expect("cancel-modal", "document.activeElement.id")
    cycle(page, "popup-theme-picker", "cancel-modal", state, modal=True)
    current_listeners = page.call("Memory.getDOMCounters")["jsEventListeners"]
    assert current_listeners == listeners, (listeners, current_listeners)

    page.key("Escape", "Escape", 27)
    page.expect("popup-open-modal", "document.activeElement.id")
    page.key("Escape", "Escape", 27)
    page.expect("open-modeless", "document.activeElement.id")
    page.expect(state, WORKSPACE_STATE)
    for value in ("1", "0"):
        click_visible(page, "#run-command")
        page.expect(value, "document.getElementById('command-result').dataset.ailaState")
    print(f"PASS 11 themes with open MDI cards/modeless and modal popups, focus, drafts, "
          f"selection, styles, geometry, and single commands; {listeners} listeners before/after")
