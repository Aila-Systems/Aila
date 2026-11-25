#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailangc}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

mkdir "$work/example"
cp -R examples/maybe/ailang.toml examples/maybe/src "$work/example/"
manifest=$work/example/ailang.toml
AILANGC="$compiler" sh native/ailang run --manifest-path "$manifest" > "$work/actual"
cat > "$work/expected" <<'EOF'
Прогноз: возможно. Ответа пока нет.
Саша: возможно. Создано намерение оставить тарелку.
Дубль пропущен. Новая реплика записана, намерение остаётся одно.
Предложение закрыто. Последний ответ: возможно. Поздний ответ отклонён.
Порог 2000 мл изменил прогноз салата. Прогноз риса сохранился, грудка не пересчитывалась.
Связь Лины с поп-музыкой появилась, изменилась и была отозвана. Личного ответа по-прежнему нет.
Ошибка вычисления сохранена отдельно. Закрытое предложение больше не пересчитывается.
EOF
cmp "$work/expected" "$work/actual"

"$compiler" --contracts --manifest-path "$manifest" > "$work/contracts"
awk '$1 == "offers.ail::forecast" && ($2 == "writes" || $2 == "inserts")' "$work/contracts" > "$work/forecast"
cat > "$work/expected" <<'EOF'
offers.ail::forecast writes Estimates[$1.offer].value
offers.ail::forecast inserts Estimates[$1.offer]
EOF
cmp "$work/expected" "$work/forecast"

printf '%s\n' 'Maybe replies, scoped fact subscriptions, estimate changes and forecast errors verified.'
