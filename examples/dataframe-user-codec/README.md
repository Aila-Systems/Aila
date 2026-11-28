# External AILang codec

This standalone package registers a provider using only the public APIs of
`data-codecs` and DataFrame. Its wire record is five bytes. It contains a
big-endian unsigned 16-bit sensor ID, a big-endian signed 16-bit temperature,
and XOR8 over the four data bytes. A reference record contains ID 258 and
temperature −2, with the independently determined bytes `01 02 FF FE 02`.

~~~sh
ailang test --manifest-path examples/dataframe-user-codec/ailang.toml
ailang build --manifest-path examples/dataframe-user-codec/ailang.toml --target-dir target/user-codec
printf '\001\002\377\376\002' |
    target/user-codec/debug/dataframe-user-codec |
    od -An -tx1
~~~

## Собственный кодек

`SampleCodec` публикует версию, направления и предельный размер через
`CodecProvider`. Пример собирает `BinaryLayout` при подключении провайдера.
`CodecRegistration` проверяет направление до исполнения конвейера. Затем
приложение читает кадры из stdin, проверяет XOR, получает типизированные
записи и заново собирает кадры в stdout через `writeTable`. Тест отдельно
проверяет запрет канонической записи у провайдера только для чтения.

[API кодеков](../../packages/data-codecs/README.md)
