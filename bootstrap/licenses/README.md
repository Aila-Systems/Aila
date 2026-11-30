# Windows SDK licenses

The Windows SDK contains an FFI bridge and launcher built with GCC and the MinGW-w64 runtime. The bridge statically links libffi. The [packager](../package-windows-sdk.sh) copies the applicable notices into `licenses/` inside the ZIP.

- [libffi 3.5.2](https://github.com/libffi/libffi/blob/v3.5.2/LICENSE)
- [MinGW-w64 13.0.0 runtime](https://github.com/mingw-w64/mingw-w64/blob/v13.0.0/COPYING.MinGW-w64-runtime/COPYING.MinGW-w64-runtime.txt)
- [GPL 3.0](https://www.gnu.org/licenses/gpl-3.0.html) and [GCC Runtime Library Exception 3.1](https://www.gnu.org/licenses/gcc-exception-3.1.html)

For a custom `AILA_MINGW_SYSROOT`, set `AILA_MINGW_LIBFFI_LICENSE` to the license shipped with its libffi build if the packager cannot locate it. For a toolchain with a different MinGW-w64 runtime notice, pass that file through `AILA_MINGW_RUNTIME_NOTICE`.
