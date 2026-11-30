#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compiler=$(realpath "${1:-target/native/ailac}")
export AILAC="$compiler"
cli() { sh native/aila "$@"; }
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

sh examples/maybe/check-dependencies.sh "$compiler"

# An authorized read through a helper must reach the compiler's report.
# In this fixture only the rule body and its access contract have changed.
mutation=$work/dependency-mutation
mkdir "$mutation"
cp -R examples/maybe/aila.toml examples/maybe/src examples/maybe/report-routes.aila "$mutation/"
policy=$mutation/src/offers.aila
python3 - "$policy" <<'PY'
from pathlib import Path
import sys

source = Path(sys.argv[1])
program = source.read_text()
rice = ("function evaluateRice(input: EvaluationKey) -> Evaluation\n"
        "    reads Beer[input.person], Hunger[input.person]\n{\n")
assert program.count(rice) == 1
helper = ("function musicForRice(person: PersonId)\n"
          "    reads PopLinks[person]\n{\n"
          "    return PopLinks.has(person);\n}\n\n")
enabled = rice.replace("Hunger[input.person]", "Hunger[input.person], PopLinks[input.person]")
rule = ("    if (musicForRice(input.person)) {\n"
        "        return Evaluation { value: EstimateValue.Yes, error: EvaluationError.None, reason: Reason.PopAffinity };\n"
        "    }\n")
source.write_text(program.replace(rice, helper + enabled + rule))
source.with_name("ungranted.txt").write_text(program.replace(rice, helper + rice + rule))
PY
status=0
sh examples/maybe/check-dependencies.sh "$compiler" "$mutation" 2> "$work/dep-error" || status=$?
[ "$status" = 2 ]
read_line=$(awk '/return PopLinks.has\(person\);/ {print NR}' "$policy")
grep -Fq "$policy:$read_line:12: DEP001 evaluateRice reads PopLinks[\$1.person]" "$work/dep-error"
sed -i 's/evaluateRice\\tBeer\\tHunger/evaluateRice\\tBeer\\tHunger\\tPopLinks/' "$mutation/report-routes.aila"
sh examples/maybe/check-dependencies.sh "$compiler" "$mutation"
cp "$policy" "$work/authorized.aila"
cp "$mutation/src/ungranted.txt" "$policy"
status=0
sh examples/maybe/check-dependencies.sh "$compiler" "$mutation" 2> "$work/dep-error" || status=$?
[ "$status" = 2 ]
grep -Fq 'STATE014' "$work/dep-error"
cp "$work/authorized.aila" "$policy"
cat >> "$policy" <<'AIL'

export function verifyAddedRead() {
    const offer = OfferId(17);
    seedOffer(offer, sasha(), Subject.Rice);
    let revision = observe(offer, 1);
    if (revision !== 2 || Estimates.has(offer)) { fail(); }
    if (publishPopLink(lina(), Affinity.Likes, revision) !== revision) { fail(); }
    revision = publishPopLink(sasha(), Affinity.Likes, revision);
    if (revision !== 3 || Estimates[offer].value !== EstimateValue.Yes
        || ForecastAttempts[RevisionId(2)].cause !== Cause.PopLink || Replies.has(offer)) { fail(); }
}
AIL
printf '%s\n' 'import { verifyAddedRead } from "./src/offers.aila";' 'verifyAddedRead();' > "$mutation/verify.aila"
cli run "$mutation/verify.aila"

mkdir "$work/example"
cp -R examples/maybe/aila.toml examples/maybe/src examples/maybe/emit-trace.aila \
    examples/maybe/replay.aila examples/maybe/history.aila "$work/example/"
manifest=$work/example/aila.toml
AILAC="$compiler" sh native/aila run --manifest-path "$manifest" > "$work/actual"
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
awk '$1 == "offers.aila::forecast" && ($2 == "writes" || $2 == "inserts")' "$work/contracts" > "$work/forecast"
cat > "$work/expected" <<'EOF'
offers.aila::forecast writes Estimates[$1.offer].value
offers.aila::forecast inserts Estimates[$1.offer]
EOF
cmp "$work/expected" "$work/forecast"

mkdir -p "$work/oracle/src"
cp "$manifest" "$work/oracle/"
cat "$work/example/src/offers.aila" examples/maybe/reactivity-cases.txt > "$work/oracle/src/offers.aila"
printf '%s\n' 'import { verifyReactiveTrace } from "./src/offers.aila";' 'verifyReactiveTrace();' > "$work/oracle/verify.aila"
cli run "$work/oracle/verify.aila"

replay=$work/example/replay.aila
original=$work/example/src/offers.aila
input=$work/input.ailtr
cli run "$work/example/emit-trace.aila" > "$input"
cli run "$replay" "$input" --explain > "$work/actual" 2> "$work/explain"
[ ! -s "$work/actual" ]
grep -Fq 'kind=Forecast, source=Hunger, rule=RiceBeerOrHunger, previous=Maybe, current=Missing, outcome=Changed' "$work/explain"
grep -Fq 'event=42, offer=17, person=1, kind=Reply, source=Reply, rule=AcceptReply, previous=Missing, current=Maybe, outcome=Recorded, reason=None, keepPlate=1' "$work/explain"

sed 's/emitFixture(false)/emitFixture(true)/' "$work/example/emit-trace.aila" > "$work/example/emit-other.aila"
cli run "$work/example/emit-other.aila" > "$work/other-input.ailtr"
cli run "$replay" "$work/other-input.ailtr" --explain > "$work/actual" 2> "$work/other-explain"
grep -Fq 'source=Beer, rule=RiceBeerOrHunger, previous=Maybe, current=Maybe, outcome=Unchanged, reason=Hunger' "$work/other-explain"
if grep -Fq 'current=Missing' "$work/other-explain"; then exit 1; fi

mkdir "$work/candidate"
cp -R "$work/example/aila.toml" "$work/example/src" "$replay" "$work/example/history.aila" "$work/candidate/"
candidate=$work/candidate/src/offers.aila
compare() { cli compare "$replay" "$work/candidate/replay.aila" "$input" "$@"; }

sed 's/function activeRuleVersion() { return 1; }/function activeRuleVersion() { return 2; }/' "$original" > "$candidate"
compare > "$work/comparison"
grep -Fxq 'Baseline properties PASSED ON TRACE.' "$work/comparison"
grep -Eq '^Checked baseline transition .*receiveReply \(2 executions\)\.$' "$work/comparison"
grep -Fxq 'No behavioral difference observed on this trace.' "$work/comparison"
cli run "$work/example/history.aila" "$input" > "$work/history.ailtr"
original_bytes=$(wc -c < "$work/history.ailtr")
sha256sum "$input" > "$work/input.sum"
cli run "$work/candidate/history.aila" "$input" --explain >> "$work/history.ailtr" 2> "$work/history-explain"
sha256sum -c "$work/input.sum" >/dev/null
cli run "$work/example/history.aila" "$input" > "$work/old-history.ailtr"
head -c "$original_bytes" "$work/history.ailtr" > "$work/history-prefix.ailtr"
cmp "$work/old-history.ailtr" "$work/history-prefix.ailtr"
grep -Fq 'recordedRules=1}, appliedRules=2, observation={event=42, offer=17' "$work/history-explain"

sed 's/threshold = volume >= 2000/threshold = volume >= 1900/' "$original" > "$candidate"
status=0
compare > "$work/comparison" 2> "$work/diagnostics" || status=$?
[ "$status" = 1 ]
grep -Fxq 'First transition difference at event 5.' "$work/comparison"
grep -Fq 'previous=Maybe, current=Missing, outcome=Changed' "$work/comparison"
grep -Fq 'previous=Maybe, current=Maybe, outcome=Unchanged' "$work/comparison"
cli run "$work/candidate/replay.aila" "$input" --explain > "$work/actual" 2> "$work/candidate-explain"
for report in "$work/explain" "$work/candidate-explain"; do
    grep -Eq '^AILOBS.*event=14, offer=17, person=1, kind=Forecast,.*current=Maybe' "$report"
    grep -Eq '^AILOBS.*event=43, offer=17, person=1, kind=Reply,.*current=No' "$report"
done

sed 's/kind: ObservedKind.Reply,/kind: ObservedKind.Forecast,/' "$original" > "$candidate"
status=0
compare --prefix "$work/observation-prefix.ailtr" > "$work/comparison" 2> "$work/diagnostics" || status=$?
[ "$status" = 1 ]
grep -Fxq 'First observation difference at event 7.' "$work/comparison"
grep -Fq 'event=42, offer=17, person=1, kind=Forecast, source=Reply' "$work/comparison"

sed -e '/^property journal_preserves_actor/,/^    require /d' \
    -e '/^        && after.ReplyHistory/d' \
    -e '/^    const reply = Reply {/i\    let answer = input.answer;\n    if (answer === Answer.Maybe) { answer = Answer.No; }' \
    -e '/^    const reply = Reply {/s/answer: input.answer/answer: answer/' "$original" > "$candidate"
status=0
compare --prefix "$work/reply-prefix.ailtr" > "$work/comparison" 2> "$work/diagnostics" || status=$?
[ "$status" = 1 ]
cmp "$work/observation-prefix.ailtr" "$work/reply-prefix.ailtr"
grep -Fxq 'First transition difference at event 7.' "$work/comparison"
grep -Fq 'kind=Reply, source=Reply, rule=AcceptReply, previous=Missing, current=Maybe, outcome=Recorded, reason=None, keepPlate=1' "$work/comparison"
grep -Fq 'kind=Reply, source=Reply, rule=AcceptReply, previous=Missing, current=No, outcome=Recorded, reason=None, keepPlate=0' "$work/comparison"
grep -Fxq 'Baseline property violation on the candidate draft.' "$work/diagnostics"
grep -Fq 'StateProperty: journal_preserves_actor' "$work/diagnostics"
cli run "$replay" "$work/reply-prefix.ailtr" --explain > "$work/actual" 2> "$work/prefix-explain"
grep -Eq '^AILOBS.*event=42, offer=17, person=1, kind=Reply,.*current=Maybe' "$work/prefix-explain"
if grep -Eq '^AILOBS.*event=43,' "$work/prefix-explain"; then exit 1; fi

printf '%s\n' 'Maybe replies, reactive estimates, versioned history and first replay differences verified.'
