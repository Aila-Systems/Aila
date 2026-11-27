# Миграция телеметрии для нескольких целей

Сборщик запускает генератор на машине сборки. Генератор читает объявленную схему в `sensor.reading` и выпускает юнит с миграцией AILTR v1 → v2. Условные импорты выбирают реализацию для ОС и архитектуры приложения. Платформа печатается в stderr, а данные миграции остаются в stdout.

```sh
native/ailang run examples/telemetry-normalizer/fixture.ail > reading.ailtr
native/ailang run -p telemetry-normalizer --target native < reading.ailtr
native/ailang build -p telemetry-normalizer --target aarch64-unknown-linux-gnu
native/ailang run -p telemetry-normalizer --target aarch64-unknown-linux-gnu --runner /path/to/qemu-aarch64 < reading.ailtr
native/ailang check -p telemetry-normalizer --target x86_64-pc-windows-msvc
```

Запись с температурой 23 целых градуса даёт строку `230 1`. Сценарий собирает обе цели в одном каталоге для debug и release и запускает x86-64 нативно. С указанным QEMU он также запускает AArch64, сравнивает двоичные записи AILTR и проверяет, что обе цели отклоняют усечённую запись с кодом исключения `-2001`.

```sh
AILANG_AARCH64_RUNNER=/path/to/qemu-aarch64 sh examples/telemetry-normalizer/check.sh --verify-generator-inputs
```

`--verify-generator-inputs` требует доступной трассировки чтений генератора. Без этого флага сценарий также работает в режиме локальной сборки. Без `AILANG_AARCH64_RUNNER` сценарий сообщает `BUILT` и `RUN BLOCKED` для AArch64. С `AILANG_WINDOWS_RUNNER=/path/to/wine64` и `AILANG_RISCV64_RUNNER=/path/to/qemu-riscv64` сценарий дополнительно проверяет те же данные на Windows x86-64 и Linux RISC-V 64. При отсутствии настройки для Windows она проверяется в режиме анализа.

`AILANG_CHECK_MACOS=1` добавляет сборку для macOS arm64. На Linux задайте `DARWIN_ZIG` или macOS `SDKROOT` с целевым линковщиком. `AILANG_MACOS_RUNNER` включает воспроизведение на macOS. Без исполнителя сценарий сообщает `RUN BLOCKED` после успешной сборки.
