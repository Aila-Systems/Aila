# Стартовый ELF

Стартовый `ailangc-linux-x86_64` собран из пакета [compiler](../../compiler/ailang.toml) ревизии `af7a988`. SHA-256 списка фактических входов `sources.sha256` составляет `87bc7ac07234649b9e03f219292a8eeb65d90a3f651eebd451e3554296173d34`. Поколения `stage1`, `stage2` и `stage3` совпали со стартовым ELF побайтно. Сборка сверяет `SHA256SUMS` перед его запуском.

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. При первой установке текущий seed сразу собирает исходники с объектным синтаксисом. Предшествующий ELF и его SDK закреплены вместе с рецептом перехода. [Рецепт перехода](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
