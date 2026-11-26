# Стартовый ELF

Стартовый `ailangc-linux-x86_64` собран из пакета [compiler](../../compiler/ailang.toml) ревизии `38e9c78`. SHA-256 списка фактических входов `sources.sha256` составляет `fc632189d5d2dc37de3b81eb562a9ab022a2f84f2fd893aa5a3ff8c19141d8fd`. Поколения `stage1`, `stage2` и `stage3` совпали побайтно. Сборка сверяет `SHA256SUMS` перед запуском seed.

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Текущий seed сразу собирает исходники, которые используют владеющие строки и коллекции SDK. Предшествующий ELF и совместимые исходники закреплены в рецепте перехода. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
