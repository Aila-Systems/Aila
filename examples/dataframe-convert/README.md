# AILang DataFrame conversion

The example uses a single logical schema with a UTF-8 sensor identifier and an
integer reading in `count` units. CSV has a header. Delimited text uses three
literal spaces. XML uses the `urn:ailang:telemetry` namespace. The binary
format uses a one-byte identifier length and a little-endian unsigned reading.

```sh
ailang run --manifest-path examples/dataframe-convert/ailang.toml -- memory csv - readings.csv
ailang run --manifest-path examples/dataframe-convert/ailang.toml -- csv xml readings.csv readings.xml
ailang run --manifest-path examples/dataframe-convert/ailang.toml -- xml binary readings.xml readings.bin
```

Choose `-` for stdin or stdout. For a file destination the example publishes
the result after successful completion of both codecs. Structural XML errors
at the end of the document prevent publication.

Run the conversion matrix from the repository root.

```sh
ailang build --manifest-path examples/dataframe-convert/ailang.toml
python3 examples/dataframe-convert/check.py target/dataframe-convert/debug/dataframe-convert
```

## Конвертация таблиц

Пример создаёт три записи в памяти и пишет их в CSV, разделённый текст, JSONL,
XML или двоичный файл. Во всех форматах используется общая схема. Идентификатор
`001` остаётся строкой, а показание сохраняет целый тип и единицу `count`.
При переводе в двоичный формат длина идентификатора вычисляется по байтам,
а выход за диапазон поля `raw` получает диагностику. Для файлов при ошибке
записи или чтения сохраняется прежний результат.

The explanation command shows the input row, byte range, schema and rule
versions, dependency key, and successive results for the missing, added
and removed unit.

~~~sh
ailang run --manifest-path examples/dataframe-convert/ailang.toml -- explain csv readings.csv
~~~

Команда принимает также разделённый текст, JSONL, XML и двоичный источник.
Пример для T7 выводит ожидание, 72 км/ч после добавления справочного ключа
и возвращение к ожиданию после удаления. Число вне диапазона целевого
формата сопровождается именем поля, допустимым диапазоном и значением.
