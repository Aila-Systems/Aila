# Стартовый ELF

Стартовый `ailangc-linux-x86_64` собран из пакета `compiler` ревизии `0f7d261`. SHA-256 списка фактических входов `sources.sha256` составляет `68bb81b410bd544457f9a92a7b63f72f3ce8caa84d585561176ed3a9edde556d`. В холодной сборке со стартового ELF предыдущего выпуска `stage2` и `stage3` совпали побайтно. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/ailang.toml)

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Текущий seed сразу собирает исходники, которые используют владеющие строки и коллекции SDK. Предшествующий ELF и совместимые исходники закреплены в рецепте перехода. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
