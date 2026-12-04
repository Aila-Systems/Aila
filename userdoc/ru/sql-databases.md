# SQL и ORM в Aila

**Русский** · [English](../en/sql-databases.md)

`db` задаёт общий API для параметризованного SQL. Приложение регистрирует нужные драйверы через `Registry`. Пакет `orm` использует тот же `db` и добавляет мапперы сущностей, построение запросов и планы загрузки. Сырой SQL и ORM могут работать в одной транзакции. [API драйвера](../../packages/db/src/contracts.aila) · [API ORM](../../packages/orm/src/lib.aila)

## Подключение и ресурсы

- `open` передаёт `use Connection` методу объекта `ConnectionWork`. `begin` и `prepare` передают заимствованные `Transaction` и `Statement` их обработчикам. `Statement.query` передаёт `Cursor` в `CursorWork`.
- Владельцы закрывают курсор, statement и соединение при штатном выходе из областей. Обрабатываемое исключение запускает ту же очистку. Курсор можно закрыть досрочно. Пока он активен, соединение занято текущей выборкой. Курсор копирует строку в переданный `DbValues`. Для хранения нескольких строк сохраните каждую в отдельный контейнер.
- Вне `begin` действует автокоммит. В явной области вызовите `commit` или `rollback`. При штатном выходе открытая транзакция откатывается. Повторный `begin` в той же области отклоняется. При `CommitUnknown` запись могла сохраниться. Сверьте результат на новом соединении перед любым повтором операции.
- Передавайте значения через `DbValues`. Поддержаны `NULL`, `bool`, `i64`, `f64`, UTF-8 и `Bytes`. Сырой SQL использует `$1`, `$2` в PostgreSQL и `?` в SQLite и MySQL. Отличия типов и точности описаны по драйверам. [Преобразования и ошибки](../../tech_doc/DB-ORM-ADR.md#возможности-клиентов-и-стартовая-платформа)
- `Result` сообщает категорию ошибки. `DbError` хранит безопасное сообщение, код клиента и SQLSTATE, когда они доступны. Сбой очистки учитывается отдельно от первичной ошибки через `cleanupCategory()`. [Состояния ресурсов](../../tech_doc/DB-ORM-ADR.md#состояния-и-ошибки)

## Запуск из нового проекта

Начните в корне рабочей копии с именем `Aila`. На Linux x86-64 установите C-компилятор, заголовки SQLite и libffi, а также зависимости сборки Aila из общего руководства. [Сборка компилятора](README.md#сборка-компилятора)

```sh
export AILA_SRC="$PWD"
sh bootstrap/install-native.sh
cd ..
"$AILA_SRC/native/aila" new sqlite-demo
cd sqlite-demo
mkdir native
sh "$AILA_SRC/stdlib/native/build-ffi.sh" \
    "$AILA_SRC/packages/db-sqlite/native/sqlite.c" "$PWD/native/libaila-sqlite.so" c
```

Замените содержимое `aila.toml` следующим манифестом.

```toml
[package]
name = "sqlite-demo"
version = "0.1.0"
mode = "safe"
trusted-adapters = ["std/ffi-bytes"]

[dependencies]
db = { path = "../Aila/packages/db" }
db_native = { path = "../Aila/packages/db-native" }
db_sqlite = { path = "../Aila/packages/db-sqlite" }

[ffi]
bridge = "toolchain"

[ffi.adapters]
sqlite = "native/libaila-sqlite.so"
```

Замените `src/main.aila`.

```aila
import { Connection, ConnectionWork, Cursor, CursorMode, CursorWork, DbError, DbErrorCategory,
    DbValues, Registry, Statement, StatementWork, localConfig } from "db";
import { open } from "db_native";
import { register } from "db_sqlite";

class ReadAnswer {
    init() {}

    public method run(use self, use cursor: Cursor, use error: DbError) -> Result<i64, DbErrorCategory> io {
        const row = new DbValues(1);
        const next = (use cursor).next(use row, use error);
        match next {
            Err(reason) { return Result<i64, DbErrorCategory>.Err(reason); }
            Ok(found) {
                if (!found) { fail(); }
                return Result<i64, DbErrorCategory>.Ok(row.integer(0));
            }
        }
    }
}

impl CursorWork for ReadAnswer;

class QueryAnswer {
    init() {}

    public method run(use self, use statement: Statement, use error: DbError) -> Result<i64, DbErrorCategory> io {
        const values = new DbValues(1);
        (use values).addInteger(42);
        const reader = new ReadAnswer();
        return (use statement).query(view values, CursorMode.Streamed, use reader, use error);
    }
}

impl StatementWork for QueryAnswer;

class RunDemo {
    init() {}

    public method run(use self, use connection: Connection, use error: DbError) -> Result<i64, DbErrorCategory> io {
        const work = new QueryAnswer();
        return (use connection).prepare(Bytes("SELECT ?"), use work, use error);
    }
}

impl ConnectionWork for RunDemo;

function writeNumber(value: i64) {
    if (value >= 10) { writeNumber(value / 10); }
    write(48 + value % 10);
}

const registry = new Registry(1);
const registered = register(use registry, Bytes("sqlite"));
match registered { Err(reason) { fail(); } Ok(done) { if (!done) { fail(); } } }
const config = localConfig(Bytes("sqlite"), Bytes(":memory:"));
const work = new RunDemo();
const error = new DbError();
const result = open(view registry, view config, use work, use error);
match result {
    Err(reason) { fail(); }
    Ok(value) { writeNumber(value); write("\n"); }
}
```

Выполните сборку в том же терминале.

```sh
"$AILA_SRC/native/aila" build --release
./target/release/sqlite-demo
```

Программа печатает `42`. Для файловой базы передайте путь вместо `:memory:`. Сборщик размещает адаптер и прослойку FFI рядом с программой. При переносе комплекта сохраните их и установите системную библиотеку клиента. [Упаковка FFI](../../tech_doc/FFI.md)

## ORM и готовые примеры

Добавьте в `[dependencies]` запись `orm = { path = "../Aila/packages/orm" }`. Объявите `EntitySchema`, запечатайте её через `seal()` и реализуйте `EntityMapper` для доменного типа. `EntityManager` принимает существующую транзакцию. `DataManager` ведёт отдельную транзакцию при переданном `Connection`, а методы с суффиксом `In` работают в переданной транзакции. Пакеты ORM и сырого SQL используют одно соединение.

`create` добавляет запись с ключом приложения. `save` обновляет её. Для схемы с колонкой версии `save` и `remove` сверяют старую версию. `save` увеличивает её в том же SQL-запросе. Ноль затронутых строк возвращает `BusyOrConflict`. Получите новое состояние повторной загрузкой.

`FetchPlan` выбирает локальные колонки и связи на один уровень. ORM сначала загружает страницу корневых записей, затем связанные значения пачками. При заданной сортировке первичный ключ разрешает совпадения. `FetchPage` хранит снимок после закрытия соединения. Явная проекция даёт `ReadOnlyProjection` при попытке декодировать её в редактируемую сущность. `queryCount()` показывает число выполненных `SELECT`. [Пример Customer → Orders](../../examples/database/src/orm.aila)

Из корня Aila можно выполнить оба примера на новой базе одной командой. Стенд сначала применяет схему отдельно, затем запускает приложения.

```sh
sh examples/database/check.sh sqlite release
```

[Прямой SQL, ORM и подключение к серверам](../../examples/database/README.md)

## Клиенты, платформы и возможности

| Драйвер | Проверенные версии | Подключение и таймауты | Лицензия клиента |
| --- | --- | --- | --- |
| SQLite | 3.51.2 | Файл и `:memory:`, ожидание блокировки до 500 мс | Общественное достояние. [SQLite](https://sqlite.org/copyright.html) |
| PostgreSQL | Сервер 18.3, `libpq` 18.0, требуется клиент 17 или новее | Unix-сокет, TCP с проверкой CA и имени сервера, таймауты подключения и запроса | PostgreSQL License. [PostgreSQL](https://www.postgresql.org/about/licence/) |
| MySQL | Сервер и клиент 8.4.13, официальный `libmysqlclient` | Unix-сокет, TCP с проверкой CA и имени сервера, таймаут подключения округляется вверх до секунды | GPLv2 с Universal FOSS Exception 1.0. [MySQL Community](https://downloads.mysql.com/docs/licenses/mysqld-8.4-gpl-en.pdf) · [Исключение Oracle](https://oss.oracle.com/licenses/universal-foss-exception/) |

Для TCP используйте `tcpConfig` с именем сервера и доверенным CA. Явный локальный режим задаётся в конфигурации для Unix-сокета. Все три драйвера поддерживают пошаговую выдачу строк. Проверка возможности отмены запроса или таймаута выполнения MySQL возвращает `Unsupported`. Полная приёмка выполнена на Linux x86-64. Другие ОС и архитектуры для этой матрицы имеют статус `NOT_RUN`. [Матрица и поведение при обрыве](../../tech_doc/DB-ORM-ADR.md#проверенная-сетевая-матрица)
