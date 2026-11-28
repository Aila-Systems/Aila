# AILang data-codecs 0.1.0

`data-codecs` is a standalone AILang package for schema-checked parsing and
serialization. A project may depend on it without adding DataFrame or
Navtelecom.

```toml
[dependencies]
data_codecs = { path = "packages/data-codecs" }
```

| Public API | Contract |
|---|---|
| `DataSchema`, `FieldType`, `DataRecord`, `DataTree` | Schema identity and version, stable field IDs, units, nullable and optional fields, exact value types, owned rows and structured values. Epoch and unit are explicit for timestamps. Full unsigned 64-bit values use `std/uint64.UInt64`. |
| `DelimitedDialect`, `DelimitedReader`, `DelimitedRecords`, `DelimitedRowsEncoder` | UTF-8 with a literal separator, quote and LF/CRLF settings, optional header validation and configured null/absence markers. The writer quotes embedded delimiters, newlines and ambiguous boundaries. |
| `JsonLinesReader`, `JsonRowsEncoder` | One object per line, exact numeric lexemes, nested records/lists and Base64 for bytes. The policy covers blank lines, extra keys and quarantine. Duplicate keys are rejected. |
| `XmlEvents`, `XmlMapping`, `XmlRowsReader`, `XmlRowsEncoder` | XML 1.0 in UTF-8 or BOM-tagged UTF-16 LE/BE. Map a record path by local names and URIs, including containers, attributes, typed elements and explicitly permitted nil. Structured fields preserve mixed content order. The writer produces deterministic UTF-8. DOCTYPE is rejected. |
| `BinaryLayout`, `PrefixedTextBinary`, `StreamFramer` | Compile against the logical schema before reading. Define signed and unsigned integers, LE/BE, bit fields, guarded alternatives, computed lengths and counts, and XOR/CRC ranges. Opaque payloads require known bounds. `floating(fieldId, width, littleEndian)` maps IEEE 754 binary32 and binary64 and preserves their complete wire bits. |
| `PreservedFrame`, `decodeBinaryPreserving`, `decodePrefixedPreserving` | Own a validated frame and a typed snapshot. Exact replay compares the row’s identity, range and values before sending any bytes. For a changed row, call the ordinary encoder to rebuild dependent fields. |
| `CodecRegistration`, `CodecProvider`, `standardCodecCapabilities` | Read and canonical/exact output capabilities have a version and a bounded unit. Use `CodecCapabilities.plan` before opening a source or a sink. Register a custom provider using the same `RowReader` and `RowEncoder` protocols. |

The standard capability catalog version is 1. CSV, delimited text, JSONL
and XML support exact replay of a whole document through
`dataframe.decodePreserving`. The binary layout and prefixed-text profiles
support exact replay of one frame through this package. A custom provider
declares its own capabilities.

`RowReader.next` returns 1 for an owned row, 0 for clean EOF and −1 for a
quarantined record when that policy is enabled. The caller supplies and
reuses the row slot. Copy a row with `DataRecord.copyFrom` or append it to a
batch before reuse. `StreamFramer.feed` reports how many input bytes were
accepted and stops on a complete candidate. Validate the candidate before
publishing its records. After a damaged candidate, call `advance(true)`
only when the enclosing source independently confirms the next boundary.
Use `resetTrusted` to continue from a supplied stream offset after a lost
boundary. `finish` distinguishes a tight EOF from a truncated record.

`CodecDiagnostic` carries the operation, code, category, format/version,
source, row, field, optional path and expected/actual values, and byte
interval `[firstByte, endByte)`. Offsets are zero based. Text locations are
one based when available. JSONL columns count bytes, while XML locations
follow decoded characters. An unavailable index is −1. For short or failed
writes `accepted()` reports the received prefix for that operation. Use a
new sink or explicitly reset the failed one before retrying from byte zero.

## API по-русски

Подключите по пути `data_codecs`. Пакет `dataframe` нужен только для
табличных операций и точного воспроизведения целого документа.
`DataSchema` задаёт устойчивые ID, версию, типы и единицы. `DataRecord` и
`DataTree` владеют данными. Статусы `known`, `absent`, `null`, `pending` и
`invalid` доступны вызывающему коду. Формат может требовать явного
отображения тех статусов, для которых у него отсутствует представление.

`DelimitedDialect` описывает буквальный разделитель, кавычки и окончания строк.
`JsonLinesReader` различает пропуск и null, проверяет дубликаты и умеет
продолжить с новой строки после карантина. `XmlMapping.addContainer`
задаёт путь к строкам. XML-имена сопоставляются по URI и локальному имени.
Вложенные элементы со смешанным содержимым требуют поля `record`.
`BinaryLayout.compile` проверяет связи длин, счётчиков и вариантов до чтения
байтов. `BinaryLayout.floating` связывает поля `float32` или `float64` с порядком байтов. В `DataRecord` их читают и записывают через методы `float32` / `setFloat32` и `float64` / `setFloat64`. Знак нуля и полезная нагрузка NaN сохраняются побайтно.

Версия формата, допустимые направления и единица точного вывода доступны
через `CodecCapabilities`. `CodecRegistration` связывает пользовательский
`CodecProvider` с обычным конвейером. Для точного проигрывания кадра
используйте `PreservedFrame`. При изменении значения точный режим возвращает
`OriginalChanged` до записи. Канонический энкодер пересчитывает служебные
поля со значениями новой записи.

`CodecDiagnostic` хранит код, категорию, источник, операцию, формат и версию,
номера строки и поля, диапазон байтов и при наличии ожидаемое и фактическое
значения. Байтовые смещения отсчитываются от нуля, текстовые позиции от единицы.
Неизвестная координата возвращается как −1. `SinkError` содержит число
байтов, которые приёмник успел получить.

[Внешний кодек](../../examples/dataframe-user-codec/README.md) ·
[Конвертер](../../examples/dataframe-convert/README.md) ·
[DataFrame](../dataframe/README.md) ·
[Встроенные типы f32 и f64](../../tech_doc/FLOATS.md)
