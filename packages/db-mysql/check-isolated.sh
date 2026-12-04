#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
engine=${AILA_DB_CONTAINER_ENGINE:-podman}
image=docker.io/library/mysql@sha256:8ab06871f85315a16804c7d32308089e969b40760267cac32ba7f7c5e62de090
mkdir -p target
work=$(mktemp -d "$PWD/target/db-mysql-stand.XXXXXXXX")
container=
cleanup() {
    if [ -n "$container" ]; then "$engine" rm -f "$container" >/dev/null 2>&1 || :; fi
    rm -rf -- "$work"
}
trap cleanup EXIT

umask 077
mkdir -m 755 "$work/tls"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=Aila-MySQL-test-CA \
    -keyout "$work/ca.key" -out "$work/tls/ca.pem" >"$work/openssl.log" 2>&1
openssl req -new -newkey rsa:2048 -nodes -subj /CN=localhost \
    -keyout "$work/tls/server-key.pem" -out "$work/server.csr" >>"$work/openssl.log" 2>&1
printf '%s\n' 'subjectAltName=DNS:localhost' 'extendedKeyUsage=serverAuth' >"$work/extensions"
openssl x509 -req -in "$work/server.csr" -CA "$work/tls/ca.pem" -CAkey "$work/ca.key" \
    -CAcreateserial -days 2 -extfile "$work/extensions" -out "$work/tls/server-cert.pem" >>"$work/openssl.log" 2>&1
chmod 644 "$work/tls/"*.pem
password=$(openssl rand -hex 18)
printf '%s' "$password" >"$work/client-password"
printf '%s\n' "MYSQL_ROOT_PASSWORD=$(openssl rand -hex 18)" MYSQL_DATABASE=aila_contract \
    MYSQL_USER=aila_test "MYSQL_PASSWORD=$password" >"$work/container.env"
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
container=$("$engine" run -d --network=host --security-opt label=disable --env-file "$work/container.env" \
    -v "$work/tls:/aila-tls:ro" "$image" --bind-address=127.0.0.1 --port="$port" \
    --ssl-ca=/aila-tls/ca.pem --ssl-cert=/aila-tls/server-cert.pem --ssl-key=/aila-tls/server-key.pem \
    --require-secure-transport=ON)

if ! python3 - "$port" <<'PY'
import socket
import sys
import time

address = ('127.0.0.1', int(sys.argv[1]))
deadline = time.monotonic() + 40
while time.monotonic() < deadline:
    try:
        with socket.create_connection(address, timeout=1):
            break
    except OSError:
        time.sleep(0.25)
else:
    raise SystemExit('dedicated MySQL server did not start')
PY
then
    "$engine" logs --tail 25 "$container" >&2
    exit 1
fi

sh packages/db-mysql/check.sh localhost "$port" aila_contract aila_test "$work/client-password" "$work/tls/ca.pem"
