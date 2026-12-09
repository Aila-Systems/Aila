import json


def check_mdi(page):
    def attribute(selector, name):
        return f"document.querySelector({json.dumps(selector)}).getAttribute({json.dumps(name)})"

    def location(selector):
        return page.evaluate(f"""
            (() => {{
                const bounds = document.querySelector({json.dumps(selector)}).getBoundingClientRect();
                return [bounds.left + bounds.width / 2, bounds.top + bounds.height / 2];
            }})()
        """)

    def click_visible(selector):
        page.evaluate(f"document.querySelector({json.dumps(selector)}).scrollIntoView({{block: 'nearest'}})")
        page.click(selector)

    def bounds(card):
        return f"""
            (() => {{
                const style = getComputedStyle(document.getElementById('mdi-card-{card}'));
                return [style.left, style.top, style.width, style.height].map(parseFloat);
            }})()
        """

    def state(card):
        return f"document.getElementById('mdi-card-{card}').dataset.mdiState"

    def drag(selector, dx, dy, cancel=False):
        x, y = location(selector)
        page.mouse("mouseMoved", x, y, False)
        page.mouse("mousePressed", x, y, True)
        page.mouse("mouseMoved", x + dx, y + dy, True)
        if cancel:
            page.key("Escape", "Escape", 27)
        page.mouse("mouseReleased", x + dx, y + dy, False)

    page.evaluate("document.getElementById('mdi-workspace').scrollIntoView({block: 'center'})")
    page.expect("true", "document.getElementById('mdi-card-east').dataset.mdiActive")
    page.expect([16, 14, 310, 235], bounds("north"))
    drag("#mdi-name-north", 44, 27)
    page.expect([60, 41, 310, 235], bounds("north"))
    page.expect("true", "document.getElementById('mdi-card-north').dataset.mdiActive")
    page.expect("mdi-card-north", """
        (() => {
            const a = document.getElementById('mdi-card-north').getBoundingClientRect();
            const b = document.getElementById('mdi-card-east').getBoundingClientRect();
            const x = (Math.max(a.left, b.left) + Math.min(a.right, b.right)) / 2;
            const y = (Math.max(a.top, b.top) + Math.min(a.bottom, b.bottom)) / 2;
            return document.elementFromPoint(x, y).closest('[data-mdi-card]').id;
        })()
    """)
    drag("#mdi-card-north .mdi-edge-br", 31, 16, cancel=True)
    page.expect([60, 41, 310, 235], bounds("north"))
    drag("#mdi-card-north .mdi-edge-br", 31, 16)
    page.expect([60, 41, 341, 251], bounds("north"))
    edge = location("#mdi-card-north .mdi-edge-br")
    right, bottom = page.evaluate("""
        (() => { const bounds = document.getElementById('mdi-workspace').getBoundingClientRect();
                 return [bounds.right, bounds.bottom]; })()
    """)
    drag("#mdi-card-north .mdi-edge-br", right + 8 - edge[0], bottom + 8 - edge[1])
    page.expect([0, 0], """
        (() => {
            const work = document.getElementById('mdi-workspace');
            const card = document.getElementById('mdi-card-north');
            return [work.clientWidth - card.offsetLeft - card.offsetWidth,
                work.clientHeight - card.offsetTop - card.offsetHeight];
        })()
    """)
    drag("#mdi-card-north .mdi-edge-br", -600, -400)
    page.expect([60, 41, 210, 130], bounds("north"))

    click_visible("#mdi-card-north [data-mdi-record='2']")
    page.expect("true", attribute("#mdi-card-north [data-mdi-record='2']", "aria-pressed"))
    click_visible("#mdi-draft-north")
    page.evaluate("document.getElementById('mdi-draft-north').select()")
    page.call("Input.insertText", text="Изменённый Север")
    page.evaluate("document.getElementById('mdi-body-north').scrollTop = 42")
    scroll = page.evaluate("document.getElementById('mdi-body-north').scrollTop")
    assert scroll > 0
    page.click("#mdi-card-north [data-mdi-command='1']")
    page.expect("minimized", state("north"))
    page.expect("true", "document.getElementById('mdi-card-east').dataset.mdiActive")
    page.click("#mdi-open-north")
    page.expect("normal", state("north"))
    page.expect(scroll, "document.getElementById('mdi-body-north').scrollTop")
    page.expect("Изменённый Север", "document.getElementById('mdi-draft-north').value")
    page.expect("Уточнить маршрут", "document.getElementById('mdi-draft-east').value")
    page.expect("true", attribute("#mdi-card-east [data-mdi-record='1']", "aria-pressed"))

    normal = page.evaluate(bounds("north"))
    page.click("#mdi-card-north [data-mdi-command='2']")
    page.expect("maximized", state("north"))
    page.expect(True, f"""
        {bounds("north")}.join(",") === [0, 0,
            document.getElementById('mdi-workspace').clientWidth,
            document.getElementById('mdi-workspace').clientHeight].join(",")
    """)
    page.click("#mdi-card-north [data-mdi-command='3']")
    page.expect(normal, bounds("north"))
    page.expect(scroll, "document.getElementById('mdi-body-north').scrollTop")

    page.click("#mdi-card-north [data-mdi-command='4']")
    page.expect("true", "document.getElementById('mdi-close-dialog').dataset.open")
    page.expect("mdi-close-continue", "document.activeElement.id")
    page.evaluate("document.getElementById('mdi-draft-east').focus()")
    page.expect("mdi-close-continue", "document.activeElement.id")
    page.key("Tab", "Tab", 9)
    page.expect("mdi-close-save", "document.activeElement.id")
    page.key("Escape", "Escape", 27)
    page.expect("false", "document.getElementById('mdi-close-dialog').dataset.open")
    page.expect("mdi-draft-north", "document.activeElement.id")
    page.expect("Изменённый Север", "document.getElementById('mdi-draft-north').value")

    page.click("#mdi-card-north [data-mdi-command='4']")
    page.click("#mdi-close-save")
    page.expect("closed", state("north"))
    page.expect("true", "document.getElementById('mdi-card-east').dataset.mdiActive")
    page.click("#mdi-open-north")
    page.expect("Изменённый Север", "document.getElementById('mdi-draft-north').value")
    page.evaluate("document.getElementById('mdi-draft-north').focus(); document.getElementById('mdi-draft-north').select()")
    page.call("Input.insertText", text="Удаляемый черновик")
    page.click("#mdi-card-north [data-mdi-command='4']")
    page.click("#mdi-close-discard")
    page.click("#mdi-open-north")
    page.expect("Изменённый Север", "document.getElementById('mdi-draft-north').value")
    print("PASS Aila MDI: activation, capture, resize, modes, per-card drafts/selection/scroll and dirty close")
