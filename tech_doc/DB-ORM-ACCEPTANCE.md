# Приёмка драйверов SQL и ORM

Цель первого выпуска — сырой параметризованный SQL и отдельный ORM на общем подключении и транзакции. Приёмочный стенд — Linux x86-64 с SQLite 3.51.2, PostgreSQL 18.3 с `libpq` 18.0 и MySQL Community 8.4.13 с официальным `libmysqlclient`. [Бэклог](BACKLOG-DB-ORM.md) · [Контракт и матрица](DB-ORM-ADR.md)

| Задачи | Изменённые пакеты и артефакты | Команда и результат |
| --- | --- | --- |
| DB-01, DB-02 | `std/sqlite`, `sqlite-http` и исходные замеры | `sh examples/sqlite-http/check.sh` прошла в обоих профилях. `benchmarks/db/measure-sqlite-batch.py` сохранил исходную линию на `c7e012e`. [Базовая линия](../benchmarks/db/BASELINE.md) |
| DB-03, DB-04 | Существующий SQLite-мост и ADR | В `8a63529` проверены долгий сеанс через FFI, откат, очистка при ошибке и обращение к закрытому ресурсу. Рабочий сценарий выполняется через `sh packages/db-sqlite/check.sh`. [Описание](BACKLOG-DB-ORM.md#1-инвентаризация-и-проверка-ffi) |
| DB-05, DB-06 | `db`, `db-native` | `aila test --manifest-path packages/db/aila.toml` и `sh packages/db-native/check.sh` прошли в обоих профилях. Покрыты неизвестный драйвер, несколько регистраций, четвёртый адаптер, типы, курсоры, ошибки и очистка. [Тесты ядра](../packages/db/tests) · [Тесты областей](../packages/db-native/fixtures/scopes.aila) |
| DB-07, DB-08 | `db-sqlite`, `sqlite-http`, общий сценарий драйверов | `sh packages/db-native/contract/run-ci.sh sqlite` прошла без сети, `libpq` и MySQL-клиента. Подтверждены файловая база, внешние ключи, busy timeout, типизированный API, общая матрица и прежний HTTP-пример в обоих профилях. [Общий сценарий](../packages/db-native/contract/main.aila) |
| DB-09, DB-10, DB-11 | `db-postgres`, `db-mysql`, тестовый стенд | `run-ci.sh postgres` и `run-ci.sh mysql` прошли с реальными серверами. Проверены нативная привязка, шаги курсора, TLS, обрыв запроса, потеря ответа `commit` и восстановление либо завершение сеанса согласно контракту. Вызов серверной проверки без аргументов завершился ошибкой. [Сетевая матрица](DB-ORM-ADR.md#проверенная-сетевая-матрица) |
| DB-12, DB-13 | `orm`, мапперы и SQL-диалекты | `sh packages/orm/check.sh` и `check-driver.sh` проверили типы и устойчивый порядок страницы, включая `NULL` и совпадения сортировки. [Результаты](BACKLOG-DB-ORM.md#3-orm-и-переносимый-пример) |
| DB-14, DB-15, DB-16 | `orm`, менеджеры, версии и планы | `check-driver.sh` прошла на трёх драйверах в обоих профилях. Проверены совместная транзакция сырого SQL и ORM, использование снимков после закрытия, конфликт двух клиентов, откат, проекции и пакетная загрузка. [Проверки менеджеров](../packages/orm/fixtures/managers.aila) · [Проверки FetchPlan](../packages/orm/fixtures/fetch.aila) |
| DB-17 | `examples/database` и SQL-схема | `sh examples/database/check.sh` прошла для всех драйверов в `debug` и `release`. Операторский шаг применяет схему отдельно. Оба приложения подтвердили откат. ORM загрузил страницу с заказами двумя запросами и сохранил результат принятого обновления. [Примеры](../examples/database/README.md) |
| DB-18 | Workflow и образы тестового окружения | Локальные команды всех трёх заданий прошли. GitHub Actions подтвердил SQLite, PostgreSQL и MySQL на коммите `c1565fb5`. [Прошедший запуск](https://github.com/Aila-Systems/Aila/actions/runs/47319978796) [Workflow](../.github/workflows/database.yml) · [Локальная команда](../packages/db-native/contract/run-ci.sh) |
| DB-19 | `benchmarks/db` | По 17 пар на сценарий. Изменение p50 совместимого API — −0,38%, 0,00% и −0,13%, порог +5% выполнен. Опубликованы пять сценариев драйвера и ORM с p50, p95, RSS и SQL-счётчиками. [Совместимость](../benchmarks/db/BASELINE.md#повторная-проверка-пакетного-api) · [Драйвер и ORM](../benchmarks/db/DRIVER-ORM.md) |
| DB-20 | `userdoc/ru`, `userdoc/en`, эта матрица | Руководства покрывают подключение, владение, ограничения, сборку, примеры, версии и лицензии. Общий код из двух руководств собран из чистой копии и напечатал `42`. [Русский](../userdoc/ru/sql-databases.md) · [English](../userdoc/en/sql-databases.md) |

Команды приёмки выполняются из корня репозитория.

```sh
sh packages/db-native/contract/run-ci.sh sqlite
sh packages/db-native/contract/run-ci.sh postgres
sh packages/db-native/contract/run-ci.sh mysql
```

Эта матрица подтверждает Linux x86-64. Другие архитектуры и ОС имеют статус `NOT_RUN`.
