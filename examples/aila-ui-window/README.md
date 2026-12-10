# Окно Aila UI из JSON

Окно и кнопка описаны в `window.json`. Прикладной код регистрирует `demo.countClick`. При каждом нажатии обработчик обновляет текст кнопки и показывает счётчик. `aila-ui` строит нативное окно GTK и проводит событие до обработчика. [Описание окна](window.json) · [Обработчик Айлы](src/main.aila)

Команды выполняются из корня репозитория.

```sh
native/aila build --manifest-path examples/aila-ui-window/aila.toml --release \
    --target-dir "$PWD/target/aila-ui-window"
target/aila-ui-window/release/aila-ui-window
```

Первым аргументом можно передать путь к другому JSON-описанию с той же командой. Tab переводит фокус, Enter вызывает обработчик, Escape закрывает окно.

`layout.json` открывает форму с подписью `Label` и двумя кнопками в разных контейнерах. `Stack` принимает `direction` (`vertical` или `horizontal`) и целочисленный `gap` в пикселях. По умолчанию контейнер вертикальный, с промежутком 8 px. Обе кнопки используют `demo.countClick`. [Вложенная форма](layout.json)

```sh
target/aila-ui-window/release/aila-ui-window examples/aila-ui-window/layout.json
```

## Chromium

Соберите модуль Wasm и запустите тот же исполняемый файл с `--web`. Сервер выведет локальный адрес страницы. После пути к модулю можно указать другое описание окна.

```sh
native/aila compile examples/aila-ui-window/src/browser.aila \
    target/aila-ui-window/window.wasm --target wasm32-unknown-unknown
target/aila-ui-window/release/aila-ui-window --web target/aila-ui-window/window.wasm
```

Чтобы открыть вложенную форму, добавьте `examples/aila-ui-window/layout.json` после `target/aila-ui-window/window.wasm`.

`aila-ui` строит страницу из того же JSON и использует общую таблицу стилей. `webui` отдаёт страницу, CSS, общий адаптер и Wasm. Счётчик и текст кнопки формирует тот же код Айлы, который используется в GTK. После загрузки страницы и Wasm клики работают локально. [Общая команда Айлы](src/counter.aila)
