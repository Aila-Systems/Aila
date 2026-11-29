# wide-int

`Int128` stores a signed 128-bit integer as a signed high word and an unsigned low word. `int128FromI64` sign-extends an `i64`. `plus`, `minus`, `addI64`, and `toI64` throw `-34` when the result is out of range. `addI64` updates an existing accumulator and preserves its value on overflow.

`littleEndianBytes` writes exactly 16 bytes. `readInt128Le(data, offset)` reads one value starting at the requested byte offset and throws `-61` for truncated input. `decimalBytes` returns the exact signed base-10 representation. `decimalDigits` counts the magnitude digits, including the single digit in zero.

```sh
native/ailang test -p wide-int
native/ailang test -p wide-int --release
```
