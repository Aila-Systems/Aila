def check_navigation(page):
    def attribute(node, name):
        return f"document.getElementById('{node}').getAttribute('{name}')"

    def value(node):
        return f"document.getElementById('{node}').value"

    def key(name, number):
        page.key(name, name, number, character="\r" if name == "Enter" else None)

    active = "document.activeElement.id"
    page.evaluate("document.getElementById('navigation').scrollIntoView()")
    page.click("#nav-combo")
    page.evaluate("document.getElementById('nav-combo').select()")
    page.call("Input.insertText", text="Новый контрагент")
    page.expect("Новый контрагент", value("nav-combo"))
    key("ArrowDown", 40)
    page.expect("true", attribute("nav-combo", "aria-expanded"))
    key("ArrowDown", 40)
    page.expect("nav-combo-20", attribute("nav-combo", "aria-activedescendant"))
    key("Escape", 27)
    page.expect("Новый контрагент", value("nav-combo"))
    page.expect("false", attribute("nav-combo", "aria-expanded"))
    page.click("#nav-combo-open")
    page.click("#nav-combo-20")
    page.expect("Восток", value("nav-combo"))
    page.expect("nav-combo", active)

    page.click("#nav-drop")
    page.click("#nav-drop-20")
    page.expect("true", attribute("nav-drop", "aria-expanded"))
    page.evaluate("document.getElementById('nav-drop').focus()")
    key("ArrowDown", 40)
    key("Enter", 13)
    page.expect("true", attribute("nav-drop-30", "aria-selected"))

    page.click("#nav-list-10")
    key("ArrowDown", 40)
    page.expect("true", attribute("nav-list-30", "aria-selected"))
    page.expect("nav-list-30", active)
    page.click("#nav-tab-10")
    key("ArrowRight", 39)
    page.expect("true", attribute("nav-panel-30", "data-open"))
    page.expect("false", attribute("nav-panel-10", "data-open"))

    page.click("#nav-tree-10")
    page.expect("true", attribute("nav-tree-10", "aria-expanded"))
    key("ArrowRight", 39)
    page.expect("nav-tree-20", active)
    key("Enter", 13)
    page.expect("true", attribute("nav-tree-20", "aria-selected"))

    page.click("#nav-menu")
    key("ArrowDown", 40)
    key("Enter", 13)
    page.expect("true", attribute("nav-menu-checked", "aria-checked"))
    page.click("#nav-menu")
    key("ArrowUp", 38)
    key("ArrowRight", 39)
    page.expect("true", attribute("nav-menu-submenu", "data-open"))
    key("Enter", 13)
    page.expect("Журнал открыт", "document.getElementById('nav-result').textContent")
    page.expect("nav-menu", active)
    print("PASS Aila browser navigation: editable choice, disabled options, list, tabs, tree and checked submenu")
