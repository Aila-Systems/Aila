# Стартовый `ailangc-linux-x86_64` собран из пакета `compiler` ревизии `41c08198ae5406c42a6f69168db5cc84bebb733b` с повторным использованием неизменяемых литералов `Bytes` в нативном потоке Linux x86-64. SHA-256 списка фактических входов `sources.sha256` составляет `9516b76bc0cf58cb1431a462b94b0015029f8499dca4a4246425976c9cc5398c`. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/ailang.toml)

Предыдущий ELF из `3a241a7` собирает новые исходники компилятора. Стадии 2 и 3 совпадают побайтно. Для воспроизведения перехода выполните следующие команды из корня репозитория.

```sh
mkdir -p target/previous-seed
git show 3a241a7:bootstrap/seed/ailangc-linux-x86_64 > target/previous-seed/ailangc
chmod 0755 target/previous-seed/ailangc
sh bootstrap/build.sh target/bytes-literal-transition target/previous-seed/ailangc
cmp target/bytes-literal-transition/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
```

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Рецепты перехода для более ранних поколений содержат совместимые исходники. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
