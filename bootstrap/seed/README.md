# Стартовый `ailangc-linux-x86_64`

Стартовый ELF собран из пакета `compiler` ревизии `023bf4f7ae5ac231a004def289783ba3de576f89`. В этой ревизии бэкенд x86-64 использует AVX2 для последовательного обновления проверенного диапазона ячеек. SHA-256 списка фактических входов `sources.sha256` составляет `5e2c0e1a1e04fba22f111ec76bd6cbcb354c1921134e537a403d8ca6de1c06db`. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/ailang.toml)

Предыдущий ELF из `991de4d` собирает эту ревизию на текущем SDK. Стадии 1–3 совпадают побайтно. Для воспроизведения перехода выполните команды из корня репозитория.

```sh
mkdir -p target
x86_previous=$(mktemp -d target/x86-avx2-update-previous.XXXXXX)
git show 991de4d:bootstrap/seed/ailangc-linux-x86_64 > "$x86_previous/ailangc"
chmod 0755 "$x86_previous/ailangc"
sh bootstrap/build.sh target/x86-avx2-update-transition "$x86_previous/ailangc"
cmp target/x86-avx2-update-transition/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
```

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Рецепты перехода для более ранних поколений содержат совместимые исходники. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
