# Предпросмотр отчёта

Две страницы готового табличного документа рисуются собственным рендерером GUI. Пример не выполняет запросы: данные, ячейки и стили создаются локально. Одинаковая сцена идёт в PNG и в окно `PixelWindow`.

```sh
native/aila run --manifest-path examples/gui-report/aila.toml -- --png /tmp/aila-report.png
native/aila run --manifest-path examples/gui-report/aila.toml -- --page-png /tmp/aila-report-page.png
native/aila run --manifest-path examples/gui-report/aila.toml -- --window
```

`--png` сохраняет область предпросмотра, а `--page-png` — первую страницу целиком. Для масштаба дисплея 150% используются `--png-150`, `--page-png-150` и `--window-150`. [Эталон первой страницы при 150%](fixtures/report-page-150.png) создан с `dejavu-sans-fonts-2.37-29.fc44` и HarfBuzz из стенда совместимости Debian 13; PNG сжат без изменения RGBA-пикселей. На системах с другим файлом шрифта сравнивайте расположение и цвета, а не побайтовое совпадение текста.

В окне `Right`/`Left` листают страницы, `+`/`-` меняют масштаб страницы, `Down`/`Up` прокручивают, `Escape` закрывает окно. Размер области просмотра сохраняется при масштабе страницы 150%; область можно менять размером окна.
