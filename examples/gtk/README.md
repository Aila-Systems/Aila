# Окно GTK из Aila

Пример открывает окно GTK 3 с надписью и кнопкой «Закрыть». Размеры и тексты задаются в Aila. Пакет `safe` передаёт их как `Bytes` и заимствует `Buffer<Byte>` для результата. Доверенный C-адаптер загружает `libgtk-3.so.0`, владеет виджетами и освобождает их после закрытия окна. Указатели GTK остаются внутри адаптера. [Интерфейс FFI](../../tech_doc/FFI.md)

```sh
sh bootstrap/install-native.sh
native/aila build --manifest-path examples/gtk/aila.toml
native/aila test --manifest-path examples/gtk/aila.toml
examples/gtk/target/debug/window
```

Манифест объявляет исходник адаптера. Сборщик компилирует его и помещает рядом с ELF и FFI-прослойкой SDK. Для сборки нужны C-компилятор, `pkg-config` и заголовки libffi. Для запуска нужны библиотека GTK 3 и графическая сессия.

Тест пакета проверяет ошибки протокола и выходного буфера без дисплея. Сквозная проверка проверяет диагностику запуска без дисплея, затем открывает окно через X11 и нажимает «Закрыть» клавишей Enter. Для неё нужны Xvfb, xvfb-run и xdotool.

```sh
sh examples/gtk/check.sh
```
