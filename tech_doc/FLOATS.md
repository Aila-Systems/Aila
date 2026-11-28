# Числа с плавающей точкой

AILang поддерживает IEEE 754 binary32 и binary64 как встроенные типы
`f32` и `f64`. Десятичный литерал с дробной частью или экспонентой имеет
тип `f64`. Суффикс `f32` выбирает другую ширину. Суффикс `f64` можно
указать явно, в том числе у числа без десятичной точки.

~~~ail
const seconds: f64 = 2.0;
const readingsPerSecond: f32 = 5e2f32;
const count: f64 = f64(readingsPerSecond) * seconds;
~~~

Поддержаны `+`, `-`, `*`, `/`, унарный минус и сравнения `===`,
`!==`, `<`, `<=`, `>`, `>=`. Операнды сравниваются и вычисляются в
одной ширине. `f32(value)` и `f64(value)` явно преобразуют целые `i64`
и значения с плавающей точкой. Литералы округляются прямо до выбранной
ширины по правилу ближайшего чётного, поддерживают субнормальные
значения и переполняются в бесконечность. В операции сравнения NaN
не равен даже себе, а сравнения порядка с ним дают false. Знаковые
нули равны при числовом сравнении. Для оператора `%` на `float`
компилятор выдаёт `FLOAT001`.

`f32Bits` и `f64Bits` возвращают исходные биты как `i64`.
`f32FromBits` использует младшие 32 бита, `f64FromBits` использует все
64 бита. Преобразования через биты сохраняют знак нуля и полезную
нагрузку NaN. Результат арифметики с NaN подчиняется правилам платформы.

В двоичном кодеке DataFrame логические поля `float32` и `float64`
описываются через `BinaryLayout.floating(fieldId, width, littleEndian)`.
Для них используются `DataRecord.setFloat32` / `float32` и
`setFloat64` / `float64`. Ширина задаётся в байтах. Кодек сохраняет
биты даже при канонической сборке с тем же порядком байтов. [API кодеков](../packages/data-codecs/README.md)

## Floating-point values

AILang has built-in IEEE 754 `f32` and `f64` types. Fractional and
scientific notation defaults to `f64`. Use an `f32` or `f64` suffix to
specify the width. The compiler rounds decimal literals directly to
their chosen type, ties to even.

The operators are addition, subtraction, multiplication, division,
unary minus and the six numeric comparisons. Use explicit `f32(value)`
or `f64(value)` conversions for mixed widths or integer inputs.
`f32Bits`, `f64Bits`, `f32FromBits` and `f64FromBits` round-trip the
representation. `BinaryLayout.floating` maps these values to IEEE 754
fields of either byte order without changing their bit patterns.
[Compiler tests](../tests/native/floats.ail) ·
[Binary codec tests](../packages/data-codecs/tests/binary-floats.ail)
