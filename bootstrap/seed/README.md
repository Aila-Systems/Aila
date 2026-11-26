# Стартовый ELF

Исходники `ailangc-linux-x86_64` находятся в пакете [compiler](../../compiler/ailang.toml). Первый модульный ELF выпустил переходный seed из коммита `4481842` с SHA-256 `0fd32f0b45a68f5e53236de7ef6645c0f4aa1315decb7f1e7c48c722fd24363c`. SHA-256 списка исходников `sources.sha256` составляет `37d58a3f44f609681a5fde6cc4fb793f7740355db55f2cea1fac626179320b43`. Поколения `stage1`, `stage2` и `stage3` совпали со стартовым ELF побайтно. Сборка проверяет `SHA256SUMS` перед его запуском.

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. При первой установке стартовый ELF воспроизводит закреплённый переходный компилятор с поддержкой ООП. Тот собирает активные исходники. [Рецепт перехода](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
