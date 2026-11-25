# Окно GTK из AILang

Пример открывает окно GTK 3 с надписью и кнопкой «Закрыть». AILang загружает `libgtk-3.so.0`, вызывает функции GTK и обрабатывает цикл событий через [интерфейс FFI](../../tech_doc/FFI.md). Для запуска нужна графическая сессия.

```sh
sh bootstrap/install-native.sh
sh examples/gtk/build.sh
target/gtk/window
```

Для автоматической проверки нужны Xvfb, xvfb-run и xdotool. Тест явно запускает GTK через X11 внутри виртуального дисплея.

```sh
sh examples/gtk/check.sh
```
