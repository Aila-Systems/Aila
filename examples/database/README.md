# Прямой SQL и ORM в Aila

Два запуска используют одну демонстрационную схему. [Прямой SQL](src/sql.aila) привязывает имя `O'Brien` как параметр, читает его в той же транзакции и проверяет откат. [ORM](src/orm.aila) загружает страницу клиентов с заказами за два `SELECT`, сохраняет правку и показывает конфликт после записи из второго соединения. Конфликт в многошаговой транзакции откатывает предварительную вставку.

## SQLite

Соберите инструменты Aila. Для SQLite нужны заголовки SQLite и libffi, а для команды применения схемы нужен Python 3.11 или новее. Из корня репозитория запустите команды с путём к новой базе.

```sh
sh examples/database/run.sh sqlite schema debug /tmp/aila-demo.sqlite
sh examples/database/run.sh sqlite sql debug /tmp/aila-demo.sqlite
sh examples/database/run.sh sqlite orm debug /tmp/aila-demo.sqlite
```

[Манифест схемы](schema/manifest.toml) задаёт версию и порядок SQL-файлов. Команда `schema` применяет их к пустой базе. Команда `orm` добавляет демонстрационные записи с заданными ключами. Для повторного прогона используйте новую базу.

## PostgreSQL и MySQL

Для серверной базы передайте имя хоста, порт, имя пустой базы, пользователя, путь к файлу с паролем без завершающего перевода строки и путь к доверенному CA. Нужен системный клиент соответствующего драйвера. Подключение проверяет сертификат и имя сервера. [Матрица клиентов](../../tech_doc/DB-ORM-ADR.md#проверенная-сетевая-матрица)

```sh
sh examples/database/run.sh postgres schema release localhost 5432 demo demo_user ./db-password ./ca.pem
sh examples/database/run.sh postgres orm release localhost 5432 demo demo_user ./db-password ./ca.pem
```

Для MySQL используйте `mysql` и порт своего экземпляра. Для прямого SQL используйте команду `sql`. [Регистрация драйверов](src/session.aila) использует тот же публичный API, что и оба примера.

## Воспроизводимая проверка

```sh
sh examples/database/check.sh sqlite debug
python3 -B packages/db-native/contract/stand.py postgres sh examples/database/check.sh postgres release
python3 -B packages/db-native/contract/stand.py mysql sh examples/database/check.sh mysql release
```

Каждая проверка создаёт отдельную базу, применяет схему и запускает оба примера. Для локального стенда PostgreSQL нужны `initdb`, `pg_ctl` и `createdb`. Стенд MySQL запускает закреплённый образ через Podman или через движок, указанный в `AILA_DB_CONTAINER_ENGINE`.
