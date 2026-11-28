# Стартовый `ailangc-linux-x86_64` собран из пакета `compiler` ревизии `e454715be5582d3781654682b2ddc6843da9c9b6` с целочисленными типами `i8`–`i64` и `u8`–`u64`, `bool`, обобщёнными значениями и коллекциями для Linux x86-64. SHA-256 списка фактических входов `sources.sha256` составляет `1401ce44ee85c017e6bf90c804fcbe93732c7dc8b37c18fd02595be72f042c9b`. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/ailang.toml)

Предыдущий ELF из `7fa2d42` собирает новые исходники компилятора. Стадии 2 и 3 совпадают побайтно. Для воспроизведения перехода выполните следующие команды из корня репозитория.

```sh
mkdir -p target/previous-seed
git show 7fa2d42:bootstrap/seed/ailangc-linux-x86_64 > target/previous-seed/ailangc
chmod 0755 target/previous-seed/ailangc
sh bootstrap/build.sh target/integer-types-transition target/previous-seed/ailangc
cmp target/integer-types-transition/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
```

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Рецепты перехода для более ранних поколений содержат совместимые исходники. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
