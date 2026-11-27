# Стартовый ELF

Стартовый `ailangc-linux-x86_64` собран из пакета `compiler` ревизии `30517593daec3e99b5ca47300ee744ab81d504a2` и поддерживает условные директивы Script. SHA-256 списка фактических входов `sources.sha256` составляет `337fc2e036d583e63d9edcf8d6ecc6bc2844f3944e07da10bfab5bfac8b833a4`. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/ailang.toml)

Предыдущий ELF из `db618da` собрал исходники с поддержкой директив. Стадии 2 и 3 совпали побайтно. Отдельная проверка повторила самосборку в изолированном корне и прогнала сборку пакетов и Packet replay. Для воспроизведения перехода из корня репозитория выполните следующие команды.

```sh
mkdir -p target/previous-seed
git show db618da:bootstrap/seed/ailangc-linux-x86_64 > target/previous-seed/ailangc
chmod 0755 target/previous-seed/ailangc
sh bootstrap/build.sh target/conditional-transition target/previous-seed/ailangc
cmp target/conditional-transition/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
```

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Рецепты перехода для более ранних поколений содержат совместимые исходники. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
