# Исходные эталоны миграции AILang

Ревизия `e16edbfbadea981e7b0987177ab0473e5ef53a69`. SHA-256 вывода `git archive e16edbf` — `44e8bb34a791423e732df963ae6055e6b4ef0bdd467b19f146e6a38c36817a37`. Под Fedora 44 полный прогон из чистой распаковки завершился с кодом 0, включая проверку в Bubblewrap, TUN и GTK. Самосборка из того же seed в новом каталоге заняла 9,98 с при пиковом RSS 41 472 КиБ. [Полный прогон](full.txt) · [Замер](self.txt)

```sh
repo=$PWD
baseline=$(mktemp -d)
git archive e16edbf | tar -x -C "$baseline"
python3 native/oop-inventory.py "$baseline" > target/oop-inventory.tsv
cp native/capture-oop-baseline.sh "$baseline/native/"
(
    cd "$baseline"
    sh native/check-all.sh --require-live
    sh native/capture-oop-baseline.sh "$repo/target/oop-baseline-evidence"
    /usr/bin/time -f 'Elapsed_s: %e\nPeak_RSS_KiB: %M\nExit: %x' sh bootstrap/build.sh target/oop-self
)
```

[Реестр](inventory.tsv) содержит 165 файлов `.ail` вне `target`, а также отдельно фиксирует ссылки, другие форматы, текстовые фикстуры, фрагменты команд и документации, генерацию и шаблон нового проекта. Статус `baseline` указывает маршрут проверки исходного входа, `review` требует проверить встроенный фрагмент или подобрать для него запуск. Фрагмент предложенного синтаксиса ООП помечен `proposal`.

Файлы `*.stdout`, `*.explain`, `*.properties`, `*.contracts` и `*.reads` фиксируют вывод, последовательность событий и эффекты «Возможно» и транспорта. `invalid.*` фиксируют ошибку присваивания в константу и код выхода. `traces.sha256` проверяет двоичное представление воспроизводимых трасс. Скрипт приводит путь распаковки и хешированный каталог SDK к относительным путям.
