# JavaScript

Самостоятельный пакет интерпретатора ECMAScript на Aila. В нём будут разбор и исполнение скриптов и модулей, модель значений, встроенные типы и проверки Test262. Точка входа пакета экспортирует `JavaScriptSourceKind` с вариантами `Script` и `Module`.

Веб-привязки будут находиться в `packages/web-engine/src/script/`. Веб-ядро подключит пакет на этапе WEB-08 и предоставит DOM, CSSOM, очереди задач, таймеры и `requestAnimationFrame`. [Бэклог порта](../../tech_doc/BACKLOG-WEB-ENGINE.md#javascript-и-настольные-возможности)

Самостоятельная сборка из корня репозитория использует общий каталог `target/`.

```sh
native/aila build --manifest-path packages/javascript/aila.toml --target-dir "$PWD/target"
```
