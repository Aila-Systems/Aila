# Окно Aila UI из JSON

Окно и кнопка описаны в `window.json`. Прикладной код регистрирует `demo.countClick`. При каждом нажатии обработчик обновляет текст кнопки и показывает счётчик. `aila-ui` строит нативное окно GTK и проводит событие до обработчика. [Описание окна](window.json) · [Обработчик Айлы](src/main.aila)

Команды выполняются из корня репозитория.

```sh
native/aila build --manifest-path examples/aila-ui-window/aila.toml --release \
    --target-dir "$PWD/target/aila-ui-window"
target/aila-ui-window/release/aila-ui-window
```

Первым аргументом можно передать путь к другому JSON-описанию с той же командой. Tab переводит фокус, Enter вызывает обработчик, Escape закрывает окно.
