# Стартовый `ailac-linux-x86_64`

Стартовый ELF собран из пакета `compiler` с исходниками `.aila` и манифестом `aila.toml`. SHA-256 списка фактических входов `sources.sha256` составляет `be38be001cf2bbd0dc99756c8dd72b5f1772c0867bef28d76a47f09224b35702`. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/aila.toml)

Предыдущий ELF из `23fc9b8` читает манифесты и импорты под прежними именами. При его запуске процедура перехода готовит временную копию дерева со старыми путями и компилирует из неё `ailac`, который уже читает новый SDK. Переходный компилятор и стадии 1–3 совпадают побайтно. Для воспроизведения выполните команды из корня репозитория. [Процедура перехода](../build-rename-bridge.sh)

```sh
mkdir -p target
aila_previous=$(mktemp target/aila-predecessor.XXXXXX)
git show 23fc9b8:bootstrap/seed/ailangc-linux-x86_64 > "$aila_previous"
chmod 0755 "$aila_previous"
sh bootstrap/build.sh target/aila-rename-transition "$aila_previous"
cmp target/aila-rename-transition/stage3/ailac bootstrap/seed/ailac-linux-x86_64
```

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Рецепты перехода для более ранних поколений содержат совместимые исходники. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailac
install -m 0755 target/native-bootstrap/stage3/ailac bootstrap/seed/ailac-linux-x86_64
sha256sum bootstrap/seed/ailac-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите исходную ревизию или SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
