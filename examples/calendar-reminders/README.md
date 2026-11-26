# Календарь напоминаний

Демо назначает напоминания на 09:00 в `Europe/Warsaw` с 28 по 30 марта 2026 года. `ManualClocks` продвигает независимые часы, а одноразовый `DeadlineTimer` выдаёт каждое напоминание по монотонному сроку.

```sh
native/ailang run -p calendar-reminders -- stdlib/tests/fixtures/tzif/warsaw-2026b.tzif
sh examples/calendar-reminders/check.sh
```

Проверка фиксирует IANA tzdata 2026b по SHA-256. При `--gap` местное 02:30 29 марта отклоняется до создания таймера. [Фикстура](../../stdlib/tests/fixtures/tzif/README.md)
