# Проверки Aila

`sh native/check-all.sh` устанавливает `ailac` из seed, проверяет стиль командой `aila fmt --check --workspace`, собирает рабочее пространство и запускает пакетные тесты в `debug` и `release`, нативные регрессии, проверки свойств и сквозные примеры. Сценарии, которым недоступно нужное окружение, выводят `SKIP` с причиной. `--require-live` считает пропуск сквозного сценария ошибкой. [Команды отдельных пакетов](BOOTSTRAP.md#тесты-пакета) · [Общий прогон](../native/check-all.sh)

В Gitea Actions задача запускается после изменения `main` на выделенном Linux x86-64 runner с меткой `aila-linux-x86_64:host`. Нужны GNU coreutils и tar, awk, binutils, bubblewrap, Python 3, C и C++ компиляторы, `pkg-config` и заголовки libffi. Для сквозного прогона нужны `ip`, `unshare`, `nsenter`, `ping`, `/dev/net/tun`, поддержка пользовательских и сетевых пространств имён, GTK 3, Xvfb, `xvfb-run` и `xdotool`. Для `actions/checkout@v4` runner использует Node.js. [Workflow](../.gitea/workflows/aila.yml) · [Метки Gitea Runner](https://docs.gitea.com/runner/labels/)

## Компилятор и сборщик

| Участок | Проверки |
| --- | --- |
| Лексер, AST, приоритеты и строки диагностики | [Лексер](../tools/rule-text/tests/lexer.aila) · [Парсер](../compiler/tests/parser.aila) · [Файл и диапазон ошибок](../native/check-compiler-diagnostics.sh) |
| Типы, записи и перечисления | [Разрешение типов](../compiler/tests/nominal-resolution.aila) · [Номинальные типы](../native/check-nominal.sh) · [Записи](../native/check-records.sh) · [Перечисления](../native/check-enums.sh) · [Truth3](../native/check-truth3.sh) |
| Владение, `safe`, исключения, потоки и задачи | [Слияние ветвей](../compiler/tests/ownership-flow.aila) · [Граф владения](../native/check-owned-bytes.sh) · [Режим `safe`](../native/check-safe.sh) · [Параллельное выполнение](../native/check-concurrency.sh) · [Подготовка аргументов](../native/check-task-staging.sh) · [Задачи](../native/check-tasks.sh) |
| Состояние, переходы, эффекты и миграции | [Контракты состояния](../native/check-state.sh) · [Трассы и версии схем](../native/check-traces.sh) · [Отложенные зависимости и ответы](../native/check-maybe.sh) |
| Core, генерация ELF и пределы размеров | [Таблицы Core](../compiler/tests/core-storage.aila) · [Выпуск ELF](../native/check-core.sh) · [Большие исходники и графы](../native/check-capacity.sh) |
| Устойчивость и переносимость компилятора | [Замороженный эталон `v0.1.0`](compiler-robustness/BASELINE.md) · [Владельцы состояния](../native/check-compiler-layout.py) · [Кодировки asm](../native/check-asm.py) · [Цели и профили](compiler-robustness/PLATFORMS.md) |
| Юниты, пакеты, кэш, генераторы и зависимости | [Юниты](../native/check-units.sh) · [Пакеты](../native/check-packages.sh) · [Рабочее пространство](../native/check-workspace.sh) · [Команды и кэш](../native/check-build.sh) · [Генераторы](../native/check-generation.sh) · [Редактирование манифеста](../native/check-package-edit.sh) · [Версии и lock-файл](../native/check-versions.sh) |
| FFI и нативная самосборка | [C/C++ и пакетные комплекты](../native/check-ffi.sh) · [Типизированные адаптеры](../native/check-safe-ffi.sh) · [Две побайтно совпадающие стадии bootstrap](../bootstrap/verify-native.sh) |
| Форматирование исходников | [Исходные байты токенов и позиции](../tools/format/tests/source.aila) · [Эталонные файлы, повторное форматирование, диагностика и обход пакетов](../native/check-format.sh) |

## Стандартная библиотека

| Публичные контракты | Проверки |
| --- | --- |
| `std/bytes`, файлы и передача ресурсов | [Границы `Bytes` и `Buffer<Byte>`](../stdlib/tests/byte-spans.aila) · [Префикс, обычное закрытие, исключение и передача `File`](../stdlib/tests/owned-file.aila) · [Файловые дескрипторы](../native/check-owned-bytes.sh) |
| `std/fs`, `std/io`, `std/process` | [Ошибки ОС, частичная запись и атомарная замена](../native/check-files.sh) · [Аргументы, дескрипторы и буферы процесса](../tests/native/process.aila) · [Таймаут и дочерние процессы](../native/check-test-runner.sh) |
| `std/text`, `std/text-input`, `std/json`, `std/time`, `std/random` | [Числа, UTF-8, JSON, часы и случайные байты](../stdlib/tests/json.aila) · [Граница блоков UTF-8, неверная последовательность и EOF](../stdlib/tests/text-input.aila) · [Свойства JSON](../native/check-properties.sh) |
| `std/net`, `std/socket` и адаптеры Linux | [TCP, UDP, Unix socket и poll](../native/check-sockets.sh) · [Владение сокетами](../native/check-owned-sockets.sh) · [Netlink](../native/check-netlink.sh) · [TUN](../examples/tunnel/check.sh) |
| `std/http` | [Неверный тип и закрытый слушатель](../stdlib/tests/owned-http.aila) · [Параллельные серверы](../native/check-http.sh) · [Запросы, сроки ожидания и журнал](../examples/http/check.sh) |
| `std/ffi`, `std/ffi-bytes`, `std/test` | [Успешные вызовы и отклонение параметров](../native/check-ffi.sh) · [Границы буферов адаптера](../native/check-safe-ffi.sh) · [Утверждения и пропуски в `safe` и `raw`](../native/check-test-runner.sh) |

## Примеры

| Пример | Проверка |
| --- | --- |
| `hello`, `echo` и Core | [UTF-8 и двоичный ввод до байта](../native/check-examples.sh) |
| Packet и правила Probe | [Воспроизведение, сравнение и сборка политик](../native/check-examples.sh) · [Свежесть на сгенерированной трассе](../native/check-properties.sh) |
| Транспорт и «Возможно» | [Переходы и версии положений](../native/check-state.sh) · [Ответы, история и расхождение](../native/check-maybe.sh) |
| HTTP и монитор | [Живой HTTP](../examples/http/check.sh) · [Отказ и восстановление TCP, свойства и сравнение](../examples/monitor/check.sh) |
| AILT и GTK | [Два узла через UDP и TUN, ping и HTTP](../examples/tunnel/check.sh) · [Открытие и закрытие окна](../examples/gtk/check.sh) |
| WebView | [HTML/JS, проверка команд и воспроизведение событий](../examples/webview/check.sh). Живой сценарий запускается отдельно с WebKitGTK. |
| Исполняемые фрагменты справочника | [Извлечение, компиляция и запуск](../native/check-doc-examples.sh) |

`sh native/check-properties.sh` генерирует JSON, трассы AILTR, пакеты и повреждённые входы компилятора. `AILA_TEST_SEED` меняет начальное значение, а `AILA_FUZZ_CASES` — число случаев. При сбое вход и параметры сохраняются в `target/property-failures/`. Для ошибок обработки повреждённого исходника там же сохраняется сокращённый вход. [Генераторы и критерии](../tests/native/properties.py)
