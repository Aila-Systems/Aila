# Стартовый `ailac-linux-x86_64`

Стартовый ELF собран из пакета `compiler` с исходниками `.aila` и манифестом `aila.toml`. SHA-256 списка фактических входов `sources.sha256` составляет `b581ad6e956b433b13dd7ddba1ffcd2bafee514c6f54c2ab4d443c713bd628a8`. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/aila.toml)

Синтаксис `!#asm` появился в `af0c8de`. В этой ревизии исходники самого компилятора ещё читаются seed из `v0.1.0`. Собранный из неё переходный компилятор уже читает новые блоки x86-64. Чтобы воспроизвести переход, выполните команды из корня текущего репозитория.

```sh
mkdir -p target
aila_transition=$(mktemp -d target/aila-asm-transition.XXXXXX)
git archive af0c8de | tar -x -C "$aila_transition"
(cd "$aila_transition" && sh bootstrap/build.sh target/transition)
sh bootstrap/build.sh target/aila-asm-bootstrap "$aila_transition/target/transition/stage3/ailac"
cmp target/aila-asm-bootstrap/stage3/ailac bootstrap/seed/ailac-linux-x86_64
```

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Рецепт перехода со старого имени `ailangc` хранится в `407f826` и выполняется на исходниках той ревизии. [Установка](../install-native.sh) · [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailac
install -m 0755 target/native-bootstrap/stage3/ailac bootstrap/seed/ailac-linux-x86_64
sha256sum bootstrap/seed/ailac-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите исходную ревизию или SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
