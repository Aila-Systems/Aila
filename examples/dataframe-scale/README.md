# DataFrame load tests

Run these commands from the project root with the native Linux SDK. The
scripts accept the exact compiler binary used to build each program.

~~~sh
AILANG=ailang
AILANGC=ailangc
"$AILANG" build --release --manifest-path examples/dataframe-scale/ailang.toml \
    --target-dir target/dataframe-scale
"$AILANG" build --release --manifest-path examples/dataframe-scale/benchmark/ailang.toml \
    --target-dir target/dataframe-benchmark

python3 -B examples/dataframe-scale/measure.py \
    target/dataframe-scale/release/dataframe-scale "$(command -v "$AILANGC")" \
    --rows 1000000 --workers 6 --seed 17
python3 -B examples/dataframe-scale/measure.py \
    target/dataframe-scale/release/dataframe-scale "$(command -v "$AILANGC")" \
    --rows 10000000 --workers 12 --seed 17

python3 -B examples/dataframe-scale/measure-computation.py \
    target/dataframe-benchmark/release/dataframe-benchmark "$(command -v "$AILANGC")" \
    references 1000000 --workers 4 --seed 17
python3 -B examples/dataframe-scale/measure-computation.py \
    target/dataframe-benchmark/release/dataframe-benchmark "$(command -v "$AILANGC")" \
    references 10000000 --workers 12 --seed 17
python3 -B examples/dataframe-scale/measure-computation.py \
    target/dataframe-benchmark/release/dataframe-benchmark "$(command -v "$AILANGC")" \
    frames 100000
~~~

The file benchmark prepares deterministic CSV shards, then measures
reading, projection and writing to files. It hashes the ordered output
and compares it with independently computed JSONL. Together the workers
have a 64 MiB logical buffer budget, with a conservative 32 KiB bound per
worker. The Linux RSS sample separately includes the runtime's memory.

The reference benchmark uses the same generator and changes T0 through T9
among 1000 keys. It compares the status, reason and typed result for every
row against a full recomputation. It measures index creation, indexed
update and the full scalar pass separately. The full pass computes each
expected value and state from the generated inputs and calculates a
checksum, while verification of each indexed entry occurs after that
timestamp. The benchmark measures a materialized index and has its own
RSS report. On a machine with less available memory, use the 1M run or
smaller inputs that are multiples of 1000.

The frame benchmark decodes the 18-byte manufacturer archive and encodes
the same frame from independently specified field values. Each decode
checks every field. Each encode checks every byte within the measured loop.

## Стенд по-русски

Файловый тест генерирует CSV и эталонный JSONL независимо, до замера.
Он проверяет итоговый SHA-256 записей в исходном порядке и отдельно
показывает бюджет буферов и RSS. Тест пересчёта меняет 10 ключей из 1000,
сверяет значения, статусы и причины и выводит кандидатов, реально
пересчитанные и изменившиеся строки. Память индекса измеряется отдельно.
Двоичный тест повторяет опубликованный кадр и меряет чтение и сборку
раздельно. Все метрики выводятся в JSON.

[Результаты приёмки](../../tech_doc/DATAFRAME-ACCEPTANCE.md)
