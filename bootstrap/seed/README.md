# Стартовый `ailac-linux-x86_64`

Стартовый ELF собран из [пакета компилятора](../../ailac/aila.toml) в профиле `debug`. Сборка сверяет `SHA256SUMS` перед запуском. SHA-256 списка фактических входов `sources.sha256` составляет `35b58a4491d25bdff0b5d534695ce3de4d1e66e09dad508511e91635036aa8ec`. Ревизия исходников для этого seed — `c825335`.

```sh
sh bootstrap/build.sh
sh bootstrap/verify-native.sh target/native-bootstrap/stage3/ailac
cmp target/native-bootstrap/stage3/ailac bootstrap/seed/ailac-linux-x86_64
```

При обновлении seed соберите и проверьте три поколения из нового дерева, затем установите третий образ и обновите контрольную сумму.

```sh
install -m 0755 target/native-bootstrap/stage3/ailac bootstrap/seed/ailac-linux-x86_64
sha256sum bootstrap/seed/ailac-linux-x86_64 > bootstrap/seed/SHA256SUMS
```

История прежних поколений и их сценарии сборки доступны в закреплённой ревизии старого компилятора. [Эталон и команды](../../tech_doc/AILAC-REFERENCE.md)
