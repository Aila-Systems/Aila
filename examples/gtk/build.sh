#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
native/ailang ffi compile examples/gtk/window.ail "${1:-target/gtk/window}"
