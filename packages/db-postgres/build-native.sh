#!/bin/sh
set -eu
if [ "$#" -ne 1 ]; then
    printf 'usage: %s <output library>\n' "$0" >&2
    exit 2
fi
directory=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if ! pkg-config --atleast-version=17 libpq; then
    printf 'PostgreSQL adapter requires libpq 17 or newer and its development headers\n' >&2
    exit 2
fi
cflags=$(pkg-config --cflags libpq)
libraries=$(pkg-config --libs libpq)
exec "${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -fPIC -shared -Wl,-z,defs,-z,relro,-z,now \
    $cflags "$directory/native/postgres.c" $libraries -o "$1"
