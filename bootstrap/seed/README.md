# Стартовый `ailangc-linux-x86_64` собран из пакета `compiler` ревизии `8268bb92a137eeb19a31d0112adf1871a2d1deb0` и поддерживает отладочную карту исходников Linux x86-64. SHA-256 списка фактических входов `sources.sha256` составляет `43fdc57f7e1a4e7f444f72e01bbdbc01aeb03be5fa337419a4bf4f96c3f0cd4a`. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/ailang.toml)

Предыдущий ELF из `edf9a79` собирает исходники с отладочной картой. Стадии 2 и 3 совпадают побайтно. Для воспроизведения перехода выполните следующие команды из корня репозитория.

```sh
mkdir -p target/previous-seed
git show edf9a79:bootstrap/seed/ailangc-linux-x86_64 > target/previous-seed/ailangc
chmod 0755 target/previous-seed/ailangc
sh bootstrap/build.sh target/debug-map-transition target/previous-seed/ailangc
cmp target/debug-map-transition/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
```

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Рецепты перехода для более ранних поколений содержат совместимые исходники. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
