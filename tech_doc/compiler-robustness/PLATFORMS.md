# Матрица поведения Core

Шесть программ выполняют вложенные вызовы, передачу буфера, ранний выход, исключение, освобождение файловых ресурсов и два сценария состояния. Повторный и запоздалый пакеты сохраняют свежую позицию и её версию. Каждый сценарий собирается в `debug` и `release`. Скрипт проверяет архитектуру артефакта, код выхода, stdout и stderr. [Корпус и запуск](../../native/check-robustness-matrix.py) · [Повтор события](../../tests/native/robustness-repeat-event.aila)

| Цель | Стенд исполнения | Сборка | Исполнение | Ограничения `v0.1.0` в обоих профилях |
| --- | --- | --- | --- | --- |
| Linux x86-64 | AMD Ryzen 9 7950X, Linux | 12 PASS | 12 PASS | — |
| Windows x86-64 | Wine | 12 PASS | 6 PASS, 6 FAIL | `ownership`, `state-permissions` и `robustness-repeat-event` завершаются с `-38`. Сценарии передачи и очистки буфера проходят. |
| Linux AArch64 | QEMU user | 12 PASS | 8 PASS, 4 FAIL | Оба сценария `state` завершаются с `-38`. |
| Linux RISC-V 64 | QEMU user | 12 PASS | 8 PASS, 4 FAIL | Оба сценария `state` завершаются с `-38`. |
| macOS arm64 | Кросс-сборка Mach-O | 12 PASS | 12 NOT_RUN | Нужен нативный стенд macOS arm64. |

Все 14 отказов исполнения воспроизведены и историческим seed `v0.1.0`, и текущим компилятором. По каждому совпали код выхода 2 и stderr `uncaught exception: -38`. Скрипт помечает эти строки `FAIL` с отметкой совпадения с релизом. Любой новый отказ завершает проверку с кодом 1.

```sh
AILA_WINDOWS_RUNNER=$(command -v wine) \
AILA_AARCH64_RUNNER=/path/to/qemu-aarch64-static \
AILA_RISCV64_RUNNER=/path/to/qemu-riscv64-static \
python3 native/check-robustness-matrix.py --report target/robustness-matrix.json
```

Переменные раннеров принимают путь к исполняемому файлу. Без раннера скрипт собирает артефакт и пишет `NOT_RUN` для его исполнения.
