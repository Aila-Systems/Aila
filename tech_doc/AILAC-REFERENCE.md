# Исторический эталон для `ailac`

Зафиксированная ревизия компилятора и SDK — `80d901583bdfba77a83438831e7d2c27e770f9f6`. Исходники и установленные файлы SDK сверены с этой ревизией. Стартовый ELF имеет SHA-256 `b22d6c7a7af7e465ba890bb9159d094fd764eb6dcee9d6525ac9e8a26843503b`. Список из 106 фактических исходников и манифестов отсортирован по пути относительно репозитория. SHA-256 списка — `22ecd205b15d64684a2d1fc569b03b883aadc0a5b0da80ddf1c06ab2873c4079`. [Список входов](ailac-reference/inputs.sha256)

## Поведение и эффекты

Проверка дала 32 совпадения с релизным эталоном `v0.1.0`. Корпус включает импорты, числа, `safe`, владение, вложенный вызов, исключение и порядок очистки. Отдельно проверены JSON-диагностика, AILCORE с историческими байтами и результатом `BBC`, сохранение предыдущего артефакта при ошибке ввода и CLI сравнения трасс. Для усечённого AILCORE действующий компилятор добавляет в stderr стадию и номер инструкции с сохранением кода выхода и файла. [Корпус совместимости](../native/check-robustness-baseline.py) · [Результаты и исторический байткод](compiler-robustness/release-observations.json)

Релизные входы берутся из архива SHA-256 `011e9fc3bc63a86a937e9695ec682ef85ef00fe4c802de82a65ec009367d2076`. SHA-256 файла с ожидаемыми наблюдениями — `be60b86f033eab5d961899e93eb110063482afb4b5275d4089277082dffe3a84`. [Архив входов](../native/fixtures/release-inputs.tar.gz)

## Цели и профили

Корпус матрицы состоит из шести программ и запускается в `debug` и `release`. Все 60 артефактов построены, 34 исполнения прошли. Исторические ограничения дали 14 отказов с `-38`. Для 12 объектов macOS arm64 нативный запуск имеет статус `NOT_RUN`. Windows проверен через Wine 11.0 Staging, Linux AArch64 и RISC-V через QEMU user 10.2.2. Строки матрицы сохраняют исходы по отдельным программам и профилям. [Строки матрицы](ailac-reference/matrix.json) · [Ограничения платформ](compiler-robustness/PLATFORMS.md) · [Код проверки](../native/check-robustness-matrix.py)

## Самокомпиляция и память

Один прогон на профиль на Linux 7.1.3, AMD Ryzen 9 7950X, CPU 3. Время и пиковая RSS измерены GNU time. Для сравнительной приёмки нужны повторные замеры на том же стенде. Артефакт `debug` совпал со стартовым ELF побайтно.

| Профиль | Время, с | Пиковая RSS, КиБ | SHA-256 артефакта |
| --- | ---: | ---: | --- |
| `debug` | 34,57 | 174 896 | `b22d6c7a7af7e465ba890bb9159d094fd764eb6dcee9d6525ac9e8a26843503b` |
| `release` | 38,75 | 365 104 | `412e2ca2b0f36cc67533e89c985019ca0c4bacfd52d5f7cea3f418a4359edc6c` |

## Воспроизведение

Из корня актуального репозитория подготовить зафиксированный исходный снимок и стартовый компилятор рядом с его SDK.

```sh
reference_tree=$(mktemp -d)
input_checksums="$PWD/tech_doc/ailac-reference/inputs.sha256"
git archive 80d901583bdfba77a83438831e7d2c27e770f9f6 | tar -x -C "$reference_tree"
cd "$reference_tree"
sha256sum --check "$input_checksums"
sha256sum --check bootstrap/seed/SHA256SUMS
mkdir -p target/oracle
cp bootstrap/seed/ailac-linux-x86_64 target/oracle/ailac
ln -s ../../stdlib target/oracle/stdlib
seed="$PWD/target/oracle/ailac"
python3 native/check-robustness-baseline.py --compiler "$seed"
python3 native/check-robustness-matrix.py --compiler "$seed" --report target/oracle/matrix.json
for profile in debug release; do
    set --
    if [ "$profile" = release ]; then set -- --release; fi
    /usr/bin/time -f 'elapsed=%e max_rss_kib=%M' -o "target/oracle/$profile.time" \
        taskset -c 3 "$seed" "$@" --package --manifest-path compiler/aila.toml -o "target/oracle/$profile"
done
```

Для воспроизведения исполнений матрицы экспортировать `AILA_WINDOWS_RUNNER`, `AILA_AARCH64_RUNNER` и `AILA_RISCV64_RUNNER` с путями к раннерам. Для Wine в эталонном прогоне использован `WINEDEBUG=-all`.

Дифференциальные сценарии `ailac/tests/check_core.py`, `check_aarch64.py`, `check_riscv64.py` и `check_windows_x86.py` сами извлекают эту ревизию из истории Git и проверяют её контрольные суммы. В копии без Git передайте путь к подготовленному `reference_tree` через `AILA_REFERENCE_ROOT`. Для сравнения исходников тесты подают действующий SDK обеим реализациям. Для исторических ассемблера и линкера используется SDK закреплённой ревизии.

В этой же ревизии находятся прежний каталог `compiler/`, отдельный `tools/core-linker` и переходные сценарии bootstrap. Они воспроизводятся командами из этой ревизии.
