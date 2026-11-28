# Navtelecom archived telemetry

The package decodes and encodes the published NTCB envelope, FLEX
negotiation, the archive frame `~A`, and the single-record `~E` archive.
Its supported masks contain fields 1, 2, 3, 4, 7 and 19 in FLEX structure
2.0, with protocol version 1.0 or 2.0. A recorded input stores the source
identifier and the immutable context revision used for that frame.

The `~E` example uses static layout 1.0 with 37 bytes. Type 2 blocks have
16 bytes. Other blocks can be kept as opaque bytes after validation of
their length against the enclosing record. Static values are raw
physical integers so the original fixed-width bits can be reconstructed.

```sh
ailang test --manifest-path packages/navtelecom/ailang.toml
```

## Архивы Навтелеком

Эталоны в `tests/published-frames.ail` взяты со страниц 14 и 142–144
документа редакции 6.1. CRC8 сверяется по приложению Б. Контрольный кадр
`~A` заново строится из явных значений. При смене напряжения с 12052
на 12000 мВ последние байты составляют `E0 2E 8E`.

Код события вложенной записи в эталоне читается из байтов `30 25`
в порядке LE как `0x2530`. Подключение новых полей и ревизий требует
отдельных эталонов. [Протокол производителя, ред. 6.1](https://downloads.navtelecom.ru/documentation/protocol/protocol_of_information_exchange_navtelecom_v6.1_%28100621%29.pdf)
