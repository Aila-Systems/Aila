#!/bin/sh
set -eu
if [ "$#" -ne 1 ]; then
    printf 'usage: %s <output library>\n' "$0" >&2
    exit 2
fi
directory=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if ! pkg-config --exists mysqlclient; then
    printf 'MySQL adapter requires the official libmysqlclient 8.4 development package\n' >&2
    exit 2
fi
cflags=$(pkg-config --cflags mysqlclient)
libraries=$(pkg-config --libs mysqlclient)
exec "${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -fPIC -shared -Wl,-z,defs,-z,relro,-z,now \
    $cflags "$directory/native/mysql.c" $libraries -o "$1"
