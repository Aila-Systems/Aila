# Накладная

Два редактируемых поля, панель команд, меню «Ещё» и диалог подтверждения. При сужении окна команды переходят в меню. Печать и отправка выводят результат подтверждения в терминал. Форма подключает пакет `gui` через манифест.

Из корня репозитория запустите окно или сохраните кадр без дисплея.

```sh
native/aila run --manifest-path examples/gui-form/aila.toml --target-dir target/gui-form -- --form-window
native/aila run --manifest-path examples/gui-form/aila.toml --target-dir target/gui-form -- --form-window-150 packages/gui/theme/default.css
native/aila run --manifest-path examples/gui-form/aila.toml --target-dir target/gui-form -- /tmp/aila-form.png --form-wide
native/aila run --manifest-path examples/gui-form/aila.toml --target-dir target/gui-form -- /tmp/aila-menu.png --form-popup-150
```

Режимы PNG `--form-wide` и `--form-narrow` сохраняют широкую и узкую форму. `--form-popup` и `--form-dialog` показывают открытый слой. Суффикс `-150` задаёт масштаб 150%. Путь к CSS можно передать после режима.

Tab и Shift+Tab перемещают фокус. Enter активирует команду. Escape закрывает верхний слой и возвращает фокус, а из основной формы закрывает окно. В полях работают выделение, Ctrl+A, Ctrl+C, Ctrl+X, Ctrl+V и ввод через GTK IME.

Автоматические headless-тесты проверяют адаптивную раскладку, роли и имена виджетов, доступность и восстановление фокуса.

```sh
native/aila test --manifest-path examples/gui-form/aila.toml --target-dir target/gui-form
```

Живые проверки запускают окно в отдельном Xvfb при 100% и 150%. Они сравнивают кадры с PNG, проверяют клавиатуру, модальность, системный clipboard, мышь и GTK IME.

```sh
native/check-gui-form.sh
native/check-gui-layers.sh
native/check-gui-text-field.sh
native/check-gui-css.py
```

[Контракт сцены и тем](../../tech_doc/GUI-CONTRACT.md)
