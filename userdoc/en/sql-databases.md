# SQL and ORM in Aila

[Русский](../ru/sql-databases.md) · **English**

`db` provides a shared API for parameterized SQL. Applications register drivers through `Registry`. The `orm` package uses the same `db` API and adds entity mappers, query construction, and fetch plans. Raw SQL and ORM operations can share a transaction. [Driver API](../../packages/db/src/contracts.aila) · [ORM API](../../packages/orm/src/lib.aila)

## Connections and resource ownership

- `open` passes `use Connection` to a `ConnectionWork` object. `begin` and `prepare` lend a `Transaction` and a `Statement` to their handlers. `Statement.query` passes a `Cursor` to `CursorWork`.
- Each owner closes its resources when its scope exits, including when a handled exception leaves the scope. You can close the cursor early. An active cursor occupies the connection until it finishes. The cursor copies each row into the supplied `DbValues`. Use a separate container for each row you want to retain.
- Outside `begin`, operations use autocommit. Call `commit` or `rollback` to finish an explicit transaction. Normal scope exit rolls back an unfinished transaction. A nested `begin` is rejected. With `CommitUnknown`, the write may have succeeded. Check the outcome on a fresh connection before retrying it.
- Pass parameters in `DbValues`. The portable values are `NULL`, `bool`, `i64`, `f64`, UTF-8 text, and `Bytes`. Raw SQL uses `$1`, `$2` in PostgreSQL and `?` in SQLite and MySQL. Each driver's mapping defines the accepted types and precision. [Conversions and errors](../../tech_doc/DB-ORM-ADR.md#возможности-клиентов-и-стартовая-платформа)
- `Result` reports an error category. `DbError` carries a safe message, the client code, and SQLSTATE where available. A cleanup error is recorded separately through `cleanupCategory()`. [Resource states](../../tech_doc/DB-ORM-ADR.md#состояния-и-ошибки)

## Run from a new project

Start at the root of a checkout named `Aila`. On Linux x86-64, install a C compiler, SQLite and libffi development headers, and the Aila build prerequisites from the user guide. [Build the compiler](README.md#build-the-compiler)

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

Replace `aila.toml` with this manifest.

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

Replace `src/main.aila`.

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

Build in the same terminal.

```sh
"$AILA_SRC/native/aila" build --release
./target/release/sqlite-demo
```

The program prints `42`. Pass a path in place of `:memory:` to use a file database. The build tool places the adapter and the FFI bridge alongside the program. Keep both when moving the bundle and install the system client library on the destination. [FFI packaging](../../tech_doc/FFI.md)

## ORM examples

Add `orm = { path = "../Aila/packages/orm" }` under `[dependencies]`. Declare an `EntitySchema`, call `seal()`, and implement `EntityMapper` for the domain type. `EntityManager` takes an existing transaction. `DataManager` starts a transaction for a `Connection`, and its `In` methods use the supplied transaction. Raw SQL and ORM operations use the same connection.

`create` inserts a record with an application-assigned key. `save` updates it. For a versioned schema, `save` and `remove` check the previous version. `save` increments it in the same SQL statement. Zero affected rows returns `BusyOrConflict`. Reload the entity to get its current version.

`FetchPlan` selects local columns and one level of relations. The ORM fetches the ordered page of root records first and then loads related rows in batches. The primary key breaks sorting ties. `FetchPage` owns its data after the connection closes. Decoding an explicit projection into an editable entity returns `ReadOnlyProjection`. `queryCount()` reports the number of executed `SELECT` statements. [Customer → Orders example](../../examples/database/src/orm.aila)

Run both examples on a fresh database from the Aila root. The test runner applies the schema separately before launching the applications.

```sh
sh examples/database/check.sh sqlite release
```

[Raw SQL, ORM, and server connection examples](../../examples/database/README.md)

## Clients, platforms, and capabilities

| Driver | Tested versions | Transport and timeouts | Client license |
| --- | --- | --- | --- |
| SQLite | 3.51.2 | File and `:memory:`, busy timeout up to 500 ms | Public domain. [SQLite](https://sqlite.org/copyright.html) |
| PostgreSQL | Server 18.3, `libpq` 18.0, client 17 or later required | Unix socket, TCP with CA and host verification, connection and query timeouts | PostgreSQL License. [PostgreSQL](https://www.postgresql.org/about/licence/) |
| MySQL | Server and client 8.4.13, official `libmysqlclient` | Unix socket, TCP with CA and host verification, connection timeout rounded up to whole seconds | GPLv2 with the Universal FOSS Exception 1.0. [MySQL Community](https://downloads.mysql.com/docs/licenses/mysqld-8.4-gpl-en.pdf) · [Oracle exception](https://oss.oracle.com/licenses/universal-foss-exception/) |

Use `tcpConfig` with a server name and a trusted CA for TCP. Configure local mode explicitly for a Unix socket. All three drivers support stepped result delivery. Capability checks for query cancellation and the MySQL query timeout return `Unsupported`. Acceptance tests ran on Linux x86-64. The database matrix has status `NOT_RUN` on other operating systems and architectures. [Matrix and behavior on disconnection](../../tech_doc/DB-ORM-ADR.md#проверенная-сетевая-матрица)
