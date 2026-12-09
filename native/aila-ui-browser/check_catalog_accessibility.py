def check_narrow_catalog(page, factor):
    page.call("Emulation.setDeviceMetricsOverride", width=420, height=760,
              deviceScaleFactor=factor, mobile=False)
    page.expect(420, "window.innerWidth")
    page.expect([], """
        (() => {
            const targets = document.querySelectorAll(
                '.header a, #theme-picker button, #input label, #input input, #input button, ' +
                '#nav-combo, #nav-menu, #data-viewport, #country-filter, #country-open-report, ' +
                '#open-modeless, #open-modal, #mdi-open-north, #mdi-open-east');
            const overflowing = [...targets].filter(element => {
                const rect = element.getBoundingClientRect();
                return rect.width < 1 || rect.left < -1 || rect.right > window.innerWidth + 1;
            }).map(element => element.id || element.textContent.trim());
            if (document.documentElement.scrollWidth > window.innerWidth) overflowing.push('document');
            return overflowing;
        })()
    """)
    page.expect(True, """
        document.getElementById('draft-b').getBoundingClientRect().top >=
            document.getElementById('draft-a').getBoundingClientRect().bottom
    """)
    page.call("Accessibility.enable")
    try:
        nodes = page.call("Accessibility.getFullAXTree")["nodes"]
        labels = {(node.get("role", {}).get("value"), node.get("name", {}).get("value", "").strip())
                  for node in nodes if not node["ignored"]}
        required = {
            ("navigation", "Каталог"), ("navigation", "Темы оформления"),
            ("button", "Выполнить команду"), ("textbox", "Название"),
            ("textbox", "Примечание"), ("searchbox", "Поиск"),
            ("checkbox", "Уведомлять"), ("radio", "Обычный"), ("slider", "Приоритет"),
            ("listbox", "Маршруты"), ("tab", "Сводка"), ("tree", "Районы"),
            ("menubar", "Команды навигации"), ("grid", "Демонстрационные записи"),
            ("group", "Демонстрационные записи"),
            ("searchbox", "Страна, код или регион"),
        }
        missing = required - labels
        if missing:
            raise RuntimeError(f"Missing accessibility roles or names: {sorted(missing)}")
    finally:
        page.call("Accessibility.disable")

    page.evaluate("document.getElementById('input').scrollIntoView(); document.getElementById('run-command').focus()")
    page.key("Tab", "Tab", 9)
    page.expect("draft-a-name", "document.activeElement.id")
    page.expect("rgb(60, 127, 177)", "getComputedStyle(document.activeElement).borderTopColor")
    page.key("Tab", "Tab", 9, modifiers=8)
    page.expect("run-command", "document.activeElement.id")
    page.expect(True, "document.activeElement.matches(':focus-visible')")
    print("PASS catalog at 420 CSS px: controls fit, forms stack, accessibility names and visible keyboard focus")
