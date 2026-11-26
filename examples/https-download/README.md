# Загрузка HTTPS в файл

Пример использует `std/http/https` и публикует тело ответа через `Directory.atomicWrite`. Путь меняется после успешного ответа 2xx и записи всех байтов. Неудачная загрузка убирает временный файл и сохраняет прежнее содержимое.

```sh
native/ailang run --manifest-path examples/https-download/ailang.toml -- --provider
native/ailang run --manifest-path examples/https-download/ailang.toml -- \
    download.test 8443 127.0.0.1 /artifact ca.pem 1736899200 3000 5 result.bin
sh examples/https-download/check.sh
```

Аргументы задают имя узла, порт, числовой ответ DNS, путь запроса, один корневой сертификат PEM, секунды Unix для проверки сертификата, тайм-аут в миллисекундах, лимит тела в байтах и путь файла. `-` вместо IP включает системное разрешение имени. `--headers` выводит заголовки конечного ответа в stdout.

Провайдер проверяет цепочку до указанного CA и имя исходного узла. DNS-подмена для заданного адреса сохраняет имя в SNI и HTTP Host. Переходы разрешены только по HTTPS и ограничены тремя на загрузку. При переходе на другой узел сертификат проверяется для его имени. Монотонный дедлайн общий для подключения, переходов и чтения тела.

SDK принимает `HttpsOrigin`, `HttpsRequest` и `MonotonicInstant`. `HttpsResponse` владеет ограниченным телом и заголовками и записывает тело в любой `Writer`. Максимальный лимит запроса составляет 1 МиБ, заголовки имеют отдельный предел 16 КиБ. Провайдер использует libcurl 7.85+ с OpenSSL 3. Сборке нужны заголовки OpenSSL, а проверка локальных сертификатов использует CLI OpenSSL 3.5 и Python 3. [Механизм DNS-подмены](https://curl.se/libcurl/c/CURLOPT_RESOLVE.html) · [Настройка TLS-контекста](https://curl.se/libcurl/c/CURLOPT_SSL_CTX_FUNCTION.html)
