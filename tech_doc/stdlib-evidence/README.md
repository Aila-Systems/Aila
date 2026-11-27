# Приёмка стандартной библиотеки

## Упаковка и проверка нового выпуска

Создайте ZIP из нужной ревизии Git и передайте проверяющему скрипту этот же файл. Gitea Actions запускает приёмку на свежей распаковке и публикует проверенный ZIP вместе с SHA-256. При подготовке копии для передачи сохраняйте ZIP как файл. Приёмка сверяет цели обеих символических ссылок и показывает фактический тип записи при ошибке. [Workflow](../../.gitea/workflows/ailang.yml) · [Артефакты Gitea](https://docs.gitea.com/usage/actions/artifacts/)

```sh
mkdir -p target/release
git archive --format=zip --output=target/release/ailang-stdlib-linux-x86_64.zip HEAD
sh native/check-stdlib-release.sh target/release/ailang-stdlib-linux-x86_64.zip target/release/evidence
```

В новой матрице `references/results.tsv` указаны общая оценка сценария и исход каждого профиля. `NOT_RUN` означает, что профиль не начался. Если проверка среды возвращает код 77 после запуска профиля, этот профиль получает `BLOCKED`. Подробности остаются в журнале сценария.

## Итоговый выпуск Linux x86-64

**10 из 10 эталонов** прошли в `safe` в debug и release из чистого ZIP ревизии `db618dafee412874ff6bb5546ced6ca57616b0c2`. В каждом профиле прошли все 39 тестов stdlib. Полный Linux-прогон подтвердил нативный IPv6, `join all`, проверяемые FFI-провайдеры и живые сценарии. Внешнее safe-приложение собрано и запущено в изолированном корне через установленный SDK. [Матрица](final/references/results.tsv) · [Полный журнал](final/full.log) · [Проверка установленного SDK](final/installed-sdk.log)

`ailangc` ревизии `db618da` имеет SHA-256 `b2c912201917a971ce8e86f0b21d837d4524f9dbfbbb372802d4e703779f1252`. `stage2` и `stage3` совпали побайтно при сборке из обновлённого seed, seed предыдущего выпуска и исторического seed. [Обновлённый seed](final/bootstrap.log) · [Предыдущий](final/predecessor-bootstrap.log) · [Исторический](final/historical-bootstrap.log)

```sh
mkdir -p target/stdlib-release-final
git archive --format=zip --output=target/stdlib-release-final/ailang-stdlib-linux-x86_64.zip db618dafee412874ff6bb5546ced6ca57616b0c2
sh native/check-stdlib-release.sh target/stdlib-release-final/ailang-stdlib-linux-x86_64.zip target/stdlib-release-final/evidence
```

Проверка фиксирует исходную ревизию, архив, зависимости и данные. [SHA архива](final/archive.sha256) · [Окружение](final/environment.txt) · [Компилятор и tzdata](final/toolchain-and-data.sha256) · [Профили провайдеров](../STDLIB-PROVIDERS.md)

## Первый выпуск

**10 из 10 эталонов** прошли в `safe` в debug и release 26 ноября 2026 года. Проверялся чистый ZIP ревизии `3d64c51704b8dba66d38731645f88e4d4de0857a` на Fedora 44 x86-64. Полный прогон Linux завершился успешно, включая рабочее пространство, модульную самосборку, C/C++ FFI, Netlink, TUN и живое окно GTK. [Матрица эталонов](references/results.tsv) · [Полный журнал](full.log) · [Окружение](environment.txt)

Собранные `stage2` и `stage3` совпали побайтно. SHA-256 установленного `ailangc` равен `0cad7d1cd68dcc20967ef8354cef84dcb1184a34048c34dfc3ce7987dd62d39a`. Календарный эталон использовал сохранённый TZif Warsaw из IANA 2026b. [Самосборка](bootstrap.log) · [Контрольные суммы](toolchain-and-data.sha256) · [Входы компилятора](compiler-sources.sha256)

```sh
mkdir -p target/stdlib-release
git archive --format=zip --output=target/stdlib-release/ailang-stdlib-linux-x86_64.zip 3d64c51704b8dba66d38731645f88e4d4de0857a
sh native/check-stdlib-release.sh target/stdlib-release/ailang-stdlib-linux-x86_64.zip target/stdlib-release/evidence
```

У первого прогона свой архив и своя контрольная сумма. [SHA первого архива](archive.sha256)

## Замер снимков SDK

Отдельный прогон сравнил 128 снимков словаря из 1024 ключей. Пик RSS составил 1792 КиБ при освобождении после каждого чтения и 56 064 КиБ при удержании всех снимков одновременно. SHA-256 использованного компилятора равен `c1bca42c4469df4aad519dca30f6a7ccc28d773b8bea85e8ea6cfae05d9f6edc`. [Результат](snapshots.tsv) · [Сценарий измерения](../../native/measure-sdk-snapshots.sh)
