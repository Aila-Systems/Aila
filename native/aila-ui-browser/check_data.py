def check_data(page):
    rows = "[...document.querySelectorAll('#data-rows tr[data-row]')]"
    first = f"Number({rows}[0]?.dataset.row)"
    page.evaluate("document.getElementById('data').scrollIntoView()")
    page.expect("10001", "document.getElementById('data-table').getAttribute('aria-rowcount')")
    page.expect(1, first)
    if page.evaluate(f"{rows}.length > 15"):
        raise RuntimeError("The initial data viewport created more than 15 rows")
    page.click("#sample-row-3 td:nth-child(2)")
    page.expect("true", "document.getElementById('sample-row-3').getAttribute('aria-selected')")
    page.key("ArrowDown", "ArrowDown", 40)
    page.expect("Выбрана запись №4", "document.getElementById('data-selection').textContent")
    page.key("End", "End", 35)
    page.expect("sample-row-10000", "document.getElementById('data-table').getAttribute('aria-activedescendant')")
    if page.evaluate(f"{rows}.length > 15"):
        raise RuntimeError("The last data viewport created more than 15 rows")

    page.click("#data-sort")
    page.expect(10000, first)
    page.expect("Выбрана запись №10 000", "document.getElementById('data-selection').textContent")
    page.evaluate("""
        const filter = document.getElementById('data-filter');
        filter.value = '2';
        filter.dispatchEvent(new Event('change'));
    """)
    page.expect("2501", "document.getElementById('data-table').getAttribute('aria-rowcount')")
    page.expect(10000, first)
    page.evaluate("filter.value = '3'; filter.dispatchEvent(new Event('change'));")
    page.expect("Нет записей", "document.getElementById('data-rows').textContent")
    page.evaluate("""
        filter.value = '0';
        filter.dispatchEvent(new Event('change'));
        const port = document.getElementById('data-viewport');
        port.style.width = '380px';
        port.scrollLeft = 120;
        port.scrollTop = 144000;
    """)
    page.expect(120, "port.scrollLeft")
    page.expect(144000, "port.scrollTop")
    page.expect(4002, first)
    if page.evaluate(f"{rows}.length > 15"):
        raise RuntimeError("The interior data viewport created more than 15 rows")

    page.evaluate("document.getElementById('data-run').scrollIntoView()")
    page.click("#data-run")
    page.expect(False, "document.getElementById('data-progress').hasAttribute('value')")
    page.expect(False, "document.getElementById('data-loader').hidden")
    page.expect(False, "document.getElementById('data-spinner').hidden")
    page.expect("Операция завершена", "document.getElementById('data-status').textContent")
    page.expect(100, "document.getElementById('data-progress').value")
    page.expect(True, "document.getElementById('data-spinner').hidden")
    hint = page.evaluate("""
        (() => {
            const button = document.getElementById('data-hint');
            button.scrollIntoView({block: 'center'});
            const rect = button.getBoundingClientRect();
            return [rect.left + rect.width / 2, rect.top + rect.height / 2];
        })()
    """)
    page.mouse("mouseMoved", *hint, False)
    page.expect(True, "getComputedStyle(document.getElementById('data-balloon')).display !== 'none'")
    page.expect("Операция работает на демонстрационных данных.", "document.getElementById('data-balloon').textContent")
    page.evaluate("document.querySelector('#data summary').click()")
    page.expect(False, "document.querySelector('#data details').open")
    print("PASS 10,000 rows, sorting, filters, stable selection, both scroll axes, operation indicators and tooltip")
