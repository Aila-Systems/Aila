# Стартовый ELF

`ailangc-linux-x86_64` поддерживает взаимные импорты юнитов объявлений внутри пакета. Он построен предыдущим проверенным ELF с SHA-256 `7665c2af09cdaf8fc0ae768d2d3f66fbc1d44cc964e1ce5906d764db68612da3`. SHA-256 совместимого объединённого `compiler.ail` составляет `ca8b3848d00b642bc4f827b9a92066af3b33327839df48e45a45aed4d5f84d9e`. Поколения `stage2` и `stage3` совпали побайтно, а изолированная проверка запустила нативные скрипты и воспроизведение Packet. Сборка проверяет `SHA256SUMS` перед запуском стартового ELF.

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. При первой установке используется стартовый ELF. Его можно обновить после проверки нового поколения.

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите здесь ревизию или контрольную сумму исходника, из которого собран новый ELF. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
