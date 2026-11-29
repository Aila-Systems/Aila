# Стартовый `ailangc-linux-x86_64`

Стартовый ELF собран из пакета `compiler` ревизии `4543069c05bfee39970620ac7a839ec714a5aac0` с анализом живости слотов и сокращением кадров вызовов в release-бэкенде x86-64. SHA-256 списка фактических входов `sources.sha256` составляет `a7ccafdaa0df2112eca1042cd63cd4667f04667c0a6d4e99ff9fe4776bd77d15`. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/ailang.toml)

Предыдущий ELF из `b004fad` собирает эту ревизию на текущем SDK. Стадии 2 и 3 совпадают побайтно. Для воспроизведения перехода выполните команды из корня репозитория.

```sh
mkdir -p target
x86_previous=$(mktemp -d target/x86-liveness-previous.XXXXXX)
git show b004fad:bootstrap/seed/ailangc-linux-x86_64 > "$x86_previous/ailangc"
chmod 0755 "$x86_previous/ailangc"
sh bootstrap/build.sh target/x86-liveness-transition "$x86_previous/ailangc"
cmp target/x86-liveness-transition/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
```

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Рецепты перехода для более ранних поколений содержат совместимые исходники. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
