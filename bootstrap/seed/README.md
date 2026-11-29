# Стартовый `ailangc-linux-x86_64`

Стартовый ELF собран из пакета `compiler` ревизии `2de198eacd3314f69647437f59e6739960c26a45` с учётом входных слотов вызываемых функций и компактным сохранением диапазонов в release-бэкенде x86-64. SHA-256 списка фактических входов `sources.sha256` составляет `743fdfeb049baf15def8627b35708b522bdf71450806ae3bc171dc9a4b9cb2e6`. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/ailang.toml)

Предыдущий ELF из `07ad083` собирает эту ревизию на текущем SDK. Стадии 2 и 3 совпадают побайтно. Для воспроизведения перехода выполните команды из корня репозитория.

```sh
mkdir -p target
x86_previous=$(mktemp -d target/x86-call-liveness-previous.XXXXXX)
git show 07ad083:bootstrap/seed/ailangc-linux-x86_64 > "$x86_previous/ailangc"
chmod 0755 "$x86_previous/ailangc"
sh bootstrap/build.sh target/x86-call-liveness-transition "$x86_previous/ailangc"
cmp target/x86-call-liveness-transition/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
```

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Рецепты перехода для более ранних поколений содержат совместимые исходники. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
