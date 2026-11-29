# Стартовый `ailangc-linux-x86_64` собран из пакета `compiler` ревизии `408161a2bd2f1f117cfc519aa2351c0f7709a212` с адресным чтением файлов для Linux x86-64. SHA-256 списка фактических входов `sources.sha256` составляет `3ccedf65e38878fd1e8acc6087e49b6dd6c01332bda90e580ae11f06bb4023e3`. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/ailang.toml)

Предыдущий ELF из `b302ffa` собирает новые исходники компилятора. Стадии 2 и 3 совпадают побайтно. Для воспроизведения перехода выполните следующие команды из корня репозитория.

```sh
mkdir -p target/previous-seed
git show b302ffa:bootstrap/seed/ailangc-linux-x86_64 > target/previous-seed/ailangc
chmod 0755 target/previous-seed/ailangc
sh bootstrap/build.sh target/positioned-read-transition target/previous-seed/ailangc
cmp target/positioned-read-transition/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
```

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Рецепты перехода для более ранних поколений содержат совместимые исходники. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
