# Aila DataFrame 0.1.0

DataFrame is an optional Aila package. It depends on `data-codecs`. Add
Navtelecom separately when importing or writing its archive frames.

```toml
[dependencies]
data_codecs = { path = "packages/data-codecs" }
dataframe = { path = "packages/dataframe" }
```

| Public API | Contract |
|---|---|
| `DataBatch`, `TableScan.next`, `writeBatch`, `writeTable` | Bounded column batches and a streaming row-to-sink route. Row and payload capacities are explicit. A row owns its payload. A batch copies it, retains its input ID and byte range, and owns the copy. |
| `ColumnProjection.bind`, `bindExact`, `projectRows`, `ProjectedRows` | Map stable IDs, rename, or explicitly convert exact scalar values. Add an unmapped optional column as absent. Preserve the last output row when migration fails. Convert units or epochs in an explicit calculation. |
| `mapRows`, `filterRows`, `concatenate`, `sortRows` | Computed columns, three-way filtering, compatible concatenation and stable sort. Configure whether Maybe rows are dropped, kept or collected separately. Stable sort compares integers numerically and supported UTF-8 keys by their bytes. |
| `groupByWithBudget`, `GroupMean`, `JoinPlan.runChecked` | State limits in keys, rows and payload bytes. Budget failures carry the operation and `LimitExceeded`. Groups follow first occurrence. Counts keep known, null, absent, pending and invalid separate. Sum uses exact i64 coefficients and diagnoses overflow. The mean is the coefficient divided by its divisor at the declared scale. Empty known subsets have no sum or mean. |
| `CalculationPlan`, `ReferenceIndex`, `ReferenceDelta` | Validate declared dependencies and show the cycle path. Index reference reads, including missing keys. A successful delta publishes one revision and reports candidates, recalculations and changed results separately. `rebind` and `remove` update subscriptions. |
| `ReferenceIndex.explain`, `decodePreserving`, `PreservedTable` | Explain row, source coordinates, schema, rule, reference revisions, missing keys and calculation failures. Keep source byte ranges in ordinary batches. Opt in to retaining a whole document with `PreserveLimits` when exact replay is required. |

A join traverses left rows in order, with right matches in source order.
Unknown keys, including null, do not match. Many-to-one mode rejects
duplicate right keys before publishing results. A caller publishing a
whole result should hold its output batch or file private until success.
For files, the conversion example uses a temporary file and atomic rename.

An unchanged document can be replayed to any `Writer`. A difference in
values, order, row identity or positions returns `OriginalChanged` before
the sink receives bytes. Capture is materializing and budgeted separately
from streaming. When a source has no byte range, the coordinates in its
explanation are −1. An ordinary stream does not retain the source bytes.

## API по-русски

`TableScan.next` выдаёт ограниченные пакеты столбцов без накопления всего
входа. `writeBatch` пишет порцию, а `writeTable` ведёт поток от декодера до
энкодера. Выход в файл можно обернуть в атомарную публикацию, как в конвертере.

`ColumnProjection.bind` связывает устойчивые ID и переименовывает поля.
`bindExact` разрешает явную миграцию между скалярными типами. Непредставимое
значение оставляет опубликованную строку прежней. Новое необязательное поле
получает статус отсутствия. Изменение единиц и баз отсчёта требует отдельного
вычисления. Фильтр явно обрабатывает Maybe. Сортировка устойчива. Соединение
идёт в порядке левой таблицы и затем порядка правых совпадений, а null в
ключах не совпадает.

Для группировки задайте лимиты групп, ключей и строки через `GroupBudget`.
`groupByWithBudget` и `JoinPlan.runChecked` сообщают `LimitExceeded` с именем
операции. `GroupSummary` возвращает общий счётчик, счётчики каждого статуса,
сумму и среднее. Среднее хранит коэффициент, делитель и масштаб. Если в
группе нет известных значений, `hasValue()` возвращает false.

`ReferenceIndex.explain` показывает версию схемы, строку и её диапазон,
правило и ключ справочника. Строка с показанием 20 для T7 берёт коэффициент из
справочника. После добавления м/с результат равен 72 км/ч, после удаления
возвращается ожидание. Индекс снимает подписки при удалении строки и меняет
их при `rebind`. Цикл вычисляемых полей возвращается путём из ID полей.

`decodePreserving` сохраняет байты целого документа и снимок строк в
отдельном бюджете. Точный вывод начинается только после проверки снимка.
Для преобразованных данных используйте целевой энкодер.

[Конвертер и объяснение](../../examples/dataframe-convert/README.md) ·
[Измерения](../../examples/dataframe-scale/README.md) ·
[Профиль Навтелеком](../../../Navigation/README.md)
