# Стартовый ELF

`ailangc-linux-x86_64` собран из исходников компилятора с поддержкой `[ffi]` и лимитом 34 816 инструкций Core. SHA-256 объединённого `compiler.ail` составляет `b3b84c3ceccb47f6189b787c02428002166bca13110b0fe28722ba9f8109c884`. Шаги `stage1`, `stage2` и `stage3` совпадают со стартовым ELF побайтно. Сборка проверяет контрольную сумму из `SHA256SUMS` перед его запуском.

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. При первой установке используется стартовый ELF. Его можно обновить после проверки нового поколения.

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите здесь ревизию или контрольную сумму исходника, из которого собран новый ELF. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
