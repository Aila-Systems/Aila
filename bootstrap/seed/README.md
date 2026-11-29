# Стартовый `ailangc-linux-x86_64`

Стартовый ELF собран из пакета `compiler` ревизии `d16334b0ed8e620101704e5737827a8d753baa1b`. Ревизия добавляет проверку тега перед встраиванием метода, переход по флагам беззнакового сравнения и холодные блоки ошибок косвенного обновления. SHA-256 списка фактических входов `sources.sha256` составляет `0bf72b426d68adb2a8e5e64fb882031d1b3f363835a083e777357b10384d7437`. Сборка сверяет `SHA256SUMS` перед запуском seed. [Манифест компилятора](../../compiler/ailang.toml)

Предыдущий ELF из `05b8c11` собирает эту ревизию на текущем SDK. Стадии 2 и 3 совпадают побайтно. Для воспроизведения перехода выполните команды из корня репозитория.

```sh
mkdir -p target
x86_previous=$(mktemp -d target/x86-dispatch-previous.XXXXXX)
git show 05b8c11:bootstrap/seed/ailangc-linux-x86_64 > "$x86_previous/ailangc"
chmod 0755 "$x86_previous/ailangc"
sh bootstrap/build.sh target/x86-dispatch-transition "$x86_previous/ailangc"
cmp target/x86-dispatch-transition/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
```

Обычная установка пробует уже установленный компилятор и при сбое самосборки повторяет её из стартового ELF. Рецепты перехода для более ранних поколений содержат совместимые исходники. [Переход SDK](../sdk-transition/README.md) · [Переход ООП](../transition/README.md)

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailangc
install -m 0755 target/native-bootstrap/stage3/ailangc bootstrap/seed/ailangc-linux-x86_64
sha256sum bootstrap/seed/ailangc-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

При обновлении укажите ревизию стартового ELF и SHA-256 списка `sources.sha256`. [Как устроена самосборка](../../tech_doc/BOOTSTRAP.md)
