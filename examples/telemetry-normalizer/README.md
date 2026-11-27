# Миграция телеметрии для нескольких целей

Сборщик запускает генератор на машине сборки. Генератор читает объявленную схему в `sensor.reading` и выпускает юнит с миграцией AILTR v1 → v2. Условные импорты выбирают реализацию для ОС и архитектуры приложения. Платформа печатается в stderr, а данные миграции остаются в stdout.

```sh
native/ailang run examples/telemetry-normalizer/fixture.ail > reading.ailtr
native/ailang run -p telemetry-normalizer --target native < reading.ailtr
native/ailang check -p telemetry-normalizer --target aarch64-unknown-linux-gnu
native/ailang check -p telemetry-normalizer --target x86_64-pc-windows-msvc
```

Запись с температурой 23 целых градуса даёт строку `230 1`. Локальный сценарий проверяет выпуск и запуск ELF на Linux x86-64 в обоих профилях и анализ исходников для AArch64 и Windows.

```sh
sh examples/telemetry-normalizer/check.sh
```
