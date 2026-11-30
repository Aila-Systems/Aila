# Стартовый `ailangc-linux-x86_64`

Стартовый ELF собран из пакета `compiler` ревизии `7b3787fe0660bbd7d423343726c1b163f3a210ca`. SDK этой ревизии использует запас переиспользованного блока при заполнении списка и сохраняет прежний выбор ёмкости при отделении от снимка. SHA-256 списка фактических входов `sources.sha256` составляет `3ae00c1ed8bd9d71c8c346bb49da461261a7e69d9e728ca1d1bd62018aaf5c5d`. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/ailang.toml)

Предыдущий ELF из `fddc0ab` собирает эту ревизию на текущем SDK. Стадии 1–3 совпадают побайтно. Для воспроизведения перехода выполните команды из корня репозитория.

```sh
mkdir -p target
x86_previous=$(mktemp -d target/x86-list-first-span-previous.XXXXXX)
git show fddc0ab:bootstrap/seed/ailangc-linux-x86_64 > "$x86_previous/ailangc"
chmod 0755 "$x86_previous/ailangc"
sh bootstrap/build.sh target/x86-list-first-span-transition "$x86_previous/ailangc"
cmp target/x86-list-first-span-transition/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
```

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Рецепты перехода для более ранних поколений содержат совместимые исходники. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
