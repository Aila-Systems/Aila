# Стартовый `ailangc-linux-x86_64` собран из пакета `compiler` ревизии `14b1052edb06ed7c7b47e4f8700abd45394f3675` с нативным копированием диапазонов байтов. SHA-256 списка фактических входов `sources.sha256` составляет `2a165a1d680d1f856d391f1ebb4aa0fece3ef56521e55e34260cfbbc7554e913`. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/ailang.toml)

Предыдущий ELF из `2c78536` собирает промежуточный компилятор на stdlib своей ревизии. Промежуточный компилятор распознаёт новый сервис арены и собирает текущий SDK. Стадии 2 и 3 совпадают побайтно. Для воспроизведения перехода выполните команды из корня репозитория.

```sh
mkdir -p target
span_previous=$(mktemp -d target/byte-spans-previous.XXXXXX)
span_bridge=$(mktemp -d target/byte-spans-bridge.XXXXXX)
git show 2c78536:bootstrap/seed/ailangc-linux-x86_64 > "$span_previous/ailangc"
git archive 2c78536 stdlib | tar -x -C "$span_previous"
chmod 0755 "$span_previous/ailangc"
"$span_previous/ailangc" --package --manifest-path compiler/ailang.toml -o "$span_bridge/ailangc"
ln -s "$PWD/stdlib" "$span_bridge/stdlib"
sh bootstrap/build.sh target/span-io-transition "$span_bridge/ailangc"
cmp target/span-io-transition/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
```

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Рецепты перехода для более ранних поколений содержат совместимые исходники. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
