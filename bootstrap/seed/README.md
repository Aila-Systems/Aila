# Стартовый `ailac-linux-x86_64`

Стартовый ELF собран из [пакета компилятора](../../ailac/aila.toml) в профиле `debug`. Сборка сверяет `SHA256SUMS` перед запуском. SHA-256 списка фактических входов `sources.sha256` составляет `bb0664a2bfc0de1649a06a7d785d7fb0ec39298cffaad31564bb0e13c6455985`. Ревизия исходников для этого seed — `c7d60ce`.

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
