# Приёмка первого выпуска стандартной библиотеки

**10 из 10 эталонов** прошли в `safe` в debug и release 26 ноября 2026 года. Проверялся чистый ZIP ревизии `3d64c51704b8dba66d38731645f88e4d4de0857a` на Fedora 44 x86-64. Полный прогон Linux завершился успешно, включая рабочее пространство, модульную самосборку, C/C++ FFI, Netlink, TUN и живое окно GTK. [Матрица эталонов](references/results.tsv) · [Полный журнал](full.log) · [Окружение](environment.txt)

Собранные `stage2` и `stage3` совпали побайтно. SHA-256 установленного `ailangc` равен `0cad7d1cd68dcc20967ef8354cef84dcb1184a34048c34dfc3ce7987dd62d39a`. Календарный эталон использовал сохранённый TZif Warsaw из IANA 2026b. [Самосборка](bootstrap.log) · [Контрольные суммы](toolchain-and-data.sha256) · [Входы компилятора](compiler-sources.sha256)

```sh
mkdir -p target/stdlib-release
git archive --format=zip --output=target/stdlib-release/ailang-stdlib-linux-x86_64.zip 3d64c51704b8dba66d38731645f88e4d4de0857a
sh native/check-stdlib-release.sh target/stdlib-release/ailang-stdlib-linux-x86_64.zip target/stdlib-release/evidence
```

В [контрольной сумме архива](archive.sha256) закреплён файл этого прогона. Более поздние расширения SDK принимаются отдельными тестами на своих ревизиях.
