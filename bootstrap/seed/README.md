# Стартовый ELF

`ailangc-linux-x86_64` — нативный компилятор из ревизии `0ee162903aee666b1eafd68dac753e11ca0fe5ee`. Два последних поколения, собранные им из исходников AILang, побайтно совпали с этим ELF. Сборка проверяет контрольную сумму из `SHA256SUMS` перед запуском стартового файла.

Обычная установка использует уже установленный компилятор или этот ELF при первом запуске. Стартовый файл можно обновить отдельно после проверки нового поколения.

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите здесь ревизию исходников, из которых собран новый ELF. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
