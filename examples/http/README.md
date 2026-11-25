# HTTP-сервис статуса на AILang

Сервис принимает TCP-подключения на указанном интерфейсе. `GET /status` возвращает статус из файла конфигурации и добавляет запись в журнал JSON Lines.

```sh
sh bootstrap/install-native.sh
native/ailang build --manifest-path examples/http/ailang.toml
sh examples/http/check.sh
```

Сборка создаёт `examples/http/target/debug/http-probe` с импортами `std/fs`, `std/io`, `std/net`, `std/http` и `std/json`. Сервис сериализует ответ и записи журнала через `std/json`. Проверка запускает сервис на loopback в отдельном сетевом пространстве имён, проверяет обработку медленных клиентов, тайм-аут запроса и сохранение журнала после перезапуска. [Тест туннеля AILT](../tunnel/README.md) запускает этот же сервис на интерфейсе TUN.
