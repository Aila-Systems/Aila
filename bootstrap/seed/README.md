# Стартовый `ailac-linux-x86_64`

Стартовый ELF собран из [пакета компилятора](../../ailac/aila.toml) в профиле `debug`. Сборка сверяет `SHA256SUMS` перед запуском. SHA-256 списка фактических входов `sources.sha256` составляет `03502df06951174fa9c336097b38b7caae6e98c9473c98acaeea4b87c44f203b`. Ревизия исходников для этого seed — `b494aeb`.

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
