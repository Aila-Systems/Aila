# Переходный компилятор с поддержкой ООП

Ревизия переходных исходников — `46bf9148f5ac869421be5f34f2f8109bf743273f`. Архив содержит исходники компилятора, совместимую стандартную библиотеку, `rule-text` и рецепт исходной самосборки. Исторический стартовый ELF поставляется как `legacy-seed.gz`. Старый ELF сверяется с `SEED_SHA256`, оба архива — с `SHA256SUMS`, а результат — с `COMPILER_SHA256`.

```sh
sh bootstrap/build-transition.sh target/transition/ailangc
```

Когда `bootstrap/build.sh` получает исторический seed, он распознаёт его по SHA-256 и воспроизводит закреплённое поколение ООП. Для активных исходников с типизированным SDK сценарий дополнительно воспроизводит совместимый компилятор. Затем сравнивает стадии 2 и 3. [Переход SDK](../sdk-transition/README.md) · [Инструкция самосборки](../../tech_doc/BOOTSTRAP.md)

Архив воспроизводится при наличии указанной ревизии Git.

```sh
git archive --format=tar 46bf9148f5ac869421be5f34f2f8109bf743273f \
    compiler stdlib tools/rule-text bootstrap/build.sh | gzip -n > sources.tar.gz
```
