# Стартовый `ailangc-linux-x86_64` собран из пакета `compiler` ревизии `b0d366719b9a0a8fb7188617dd1b49e0940f5076` со встроенными типами IEEE 754 `f32` и `f64` для Linux x86-64. SHA-256 списка фактических входов `sources.sha256` составляет `40138d0bdd22493273a36771c6480d1f0ea561d85d806d3e08efdf5df19091b1`. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/ailang.toml)

Предыдущий ELF из `d37e7be` собирает новые исходники компилятора. Стадии 2 и 3 совпадают побайтно. Для воспроизведения перехода выполните следующие команды из корня репозитория.

```sh
mkdir -p target/previous-seed
git show d37e7be:bootstrap/seed/ailangc-linux-x86_64 > target/previous-seed/ailangc
chmod 0755 target/previous-seed/ailangc
sh bootstrap/build.sh target/ieee754-transition target/previous-seed/ailangc
cmp target/ieee754-transition/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
```

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Рецепты перехода для более ранних поколений содержат совместимые исходники. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
