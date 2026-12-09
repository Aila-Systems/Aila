# Grid из 10 000 строк

Пример показывает таблицу поступлений с закреплённым номером. Источник вычисляет значения по запросу диапазона. Для окна в 520×312 логических пикселей видны десять строк. Grid держит ещё по две соседние строки там, где они есть.

Запуск из корня репозитория.

```sh
native/aila run --manifest-path examples/gui-grid/aila.toml --target-dir target/gui-grid -- --window
native/aila run --manifest-path examples/gui-grid/aila.toml --target-dir target/gui-grid -- --window-150
native/aila run --manifest-path examples/gui-grid/aila.toml --target-dir target/gui-grid -- --png /tmp/aila-grid.png
```

Стрелки перемещают выделение по ячейкам. Home и End переходят к первой и последней строке, Page Up и Page Down листают таблицу. Колесо прокручивает её по обеим осям. Закреплённая колонка остаётся слева. Escape закрывает окно.

`GridColumns` задаёт ширину, порядок и закрепление по ID. `GridViewport` вычисляет видимый и запрашиваемый диапазоны. `GridSource` сопоставляет позицию в текущей выборке со стабильным положительным ID и возвращает ячейки в порядке колонок. `GridSelection` хранит ID строки и колонки между изменениями порядка. Отсутствующей в выборке строке соответствует позиция `-1`.

[Headless-тест](../../packages/gui/tests/grid.aila) сравнивает объём данных для 32 и 10 000 строк при одинаковом окне, проверяет закрепление, перестановку и выделение. [Проверка в Xvfb](../../native/check-gui-grid.sh) при 100% и 150% сопоставляет кадры начала таблицы и перехода к строке 10 000 с PNG.

```sh
native/aila test --manifest-path packages/gui/aila.toml --target-dir target/gui --filter grid
native/check-gui-grid.sh
```
