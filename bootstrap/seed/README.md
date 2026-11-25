# Стартовый ELF

`ailangc-linux-x86_64` собран из исходников компилятора с номинальными числовыми типами и растущими таблицами Core. SHA-256 объединённого `compiler.ail` составляет `d42125eb6982874fc0dae26010d0f2f4788ac194f2a87d90b5a69f9a2d53e856`. Шаги `stage1`, `stage2` и `stage3` совпадают со стартовым ELF побайтно. Сборка проверяет контрольную сумму из `SHA256SUMS` перед его запуском.

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. При первой установке используется стартовый ELF. Его можно обновить после проверки нового поколения.

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите здесь ревизию или контрольную сумму исходника, из которого собран новый ELF. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
