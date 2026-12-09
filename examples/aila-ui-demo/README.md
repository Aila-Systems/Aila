# Aila UI

Один документ содержит меню и разделы каталога. В разделе «Ввод» две независимые формы сохраняют и отменяют изменения. В разделе «Выбор и навигация» доступны редактируемый список, выбор склада, список маршрутов, дерево, вкладки и меню команд с подменю.

В разделе «Окна и попапы» можно открыть просмотр и поверх него вызвать модальное подтверждение. Тему можно менять внутри открытого подтверждения.

Запускайте команды из корня репозитория. `Esc` закрывает открытый список, меню или верхний попап и возвращает фокус. В GTK следующий `Esc` после закрытия всплывающих элементов закрывает окно.

```sh
sh native/aila build --manifest-path examples/aila-ui-demo/aila.toml --release \
    --target-dir "$PWD/target/aila-ui-demo"
target/aila-ui-demo/release/aila-ui-demo --window
target/aila-ui-demo/release/aila-ui-demo --window-150
```

Чтобы проверить передачу команд GPU в GTK, запустите `--window-gpu` или `--window-gpu-150`. При недоступном GL или неподдерживаемой сцене каталог предъявляет кадр, рассчитанный на CPU. Режимы `--window` и `--window-150` служат для запуска с CPU и парного сравнения.

Для проверки без дисплея запустите `--check`. Проверка охватывает команду через DOM, снятие подписки, ввод и сохранение формы, навигацию мышью и клавиатурой, подтверждение и отмену в попапах. Команда `--png target/aila-ui-demo/demo.png` сохраняет первый кадр.

## Запуск в браузере

Соберите обработчики каталога компилятором с целью `wasm32-unknown-unknown`. Режим `--web` выводит адрес локальной страницы. Порт можно передать после пути к Wasm-модулю.

```sh
mkdir -p target/aila-ui-demo
sh native/aila compile examples/aila-ui-demo/src/browser-actions.aila \
    target/aila-ui-demo/demo.wasm --target wasm32-unknown-unknown
target/aila-ui-demo/release/aila-ui-demo --web target/aila-ui-demo/demo.wasm
```

Палитра W7 и CSS кнопки основаны на исходниках 7.css v0.21.0, ревизия `7d3958e707ba97a0718638c273ffeef27ebed73c`. Общие параметры прописаны в `w7.css`, компонент читает их из `button.css`. Градиенты, заданные в дополнение к сплошным цветам, отображаются, когда их поддерживает хост. [Палитра](../../packages/aila-ui/assets/w7.css) · [Лицензия MIT](../../packages/aila-ui/assets/7css-LICENSE) · [Исходники 7.css](https://github.com/khang-nd/7.css/tree/v0.21.0/gui)
