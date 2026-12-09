# Aila UI

Один документ содержит меню и разделы каталога. В разделе «Ввод» кнопка вызывает команду Айлы и обновляет строку результата. Рядом доступен пример заблокированной кнопки.

Запускайте команды из корня репозитория. `Esc` закрывает окно.

```sh
sh native/aila build --manifest-path examples/aila-ui-demo/aila.toml --release \
    --target-dir "$PWD/target/aila-ui-demo"
target/aila-ui-demo/release/aila-ui-demo --window
target/aila-ui-demo/release/aila-ui-demo --window-150
```

Для проверки без дисплея запустите `--check`. Проверка вызывает команду через DOM, проверяет отключённую кнопку, снятие подписки и закрытие документа. Команда `--png target/aila-ui-demo/demo.png` сохраняет первый кадр.

Палитра W7 и CSS кнопки основаны на исходниках 7.css v0.21.0, ревизия `7d3958e707ba97a0718638c273ffeef27ebed73c`. Общие параметры прописаны в `w7.css`, компонент читает их из `button.css`. Градиенты, заданные в дополнение к сплошным цветам, отображаются, когда их поддерживает хост. [Палитра](../../packages/aila-ui/assets/w7.css) · [Лицензия MIT](../../packages/aila-ui/assets/7css-LICENSE) · [Исходники 7.css](https://github.com/khang-nd/7.css/tree/v0.21.0/gui)
