# Окно GTK из AILang

Пример открывает окно GTK 3 с надписью и кнопкой «Закрыть». AILang загружает `libgtk-3.so.0`, вызывает функции GTK и обрабатывает цикл событий через [интерфейс FFI](../../tech_doc/FFI.md). Для запуска нужна графическая сессия.

```sh
sh bootstrap/install-native.sh
native/ailang build --manifest-path examples/gtk/ailang.toml
examples/gtk/target/debug/window
```

Манифест подключает FFI-прослойку из SDK. Для её сборки нужны C-компилятор, `pkg-config` и заголовки libffi. Для запуска нужна установленная GTK 3.

Для автоматической проверки нужны Xvfb, xvfb-run и xdotool. Тест явно запускает GTK через X11 внутри виртуального дисплея.

```sh
sh examples/gtk/check.sh
```
