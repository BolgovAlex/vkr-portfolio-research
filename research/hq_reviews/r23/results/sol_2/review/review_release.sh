#!/bin/sh
set -eu

if [ "$#" -ne 4 ]; then
    printf '%s\n' 'Usage: sh review_release.sh REPO REVIEWED_COMMIT PYTHON CACHE' >&2
    exit 2
fi
repo=$1
reviewed=$2
python=$3
cache=$4
hq=research/hq_reviews/r23
role=$hq/results/sol_2
assignment=be13b4ece1eb43c83cd3712e0da86ad506f9b538
frozen=f5b1b270089303e21376b1de4a40d5a0994827d5
code=23b12d584d5d4b9924bde7b4258f87ad39122a68
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
test ! -f "$repo/.git/objects/info/alternates"
test "$(git -C "$repo" remote get-url origin)" = 'https://github.com/BolgovAlex/vkr-portfolio-research.git'
test "$(git -C "$repo" rev-parse "$frozen^")" = "$assignment"
test "$(git -C "$repo" rev-parse "$code^")" = "$frozen"
git -C "$repo" merge-base --is-ancestor "$code" "$reviewed"
git -C "$repo" merge-base --is-ancestor "$reviewed" HEAD
git -C "$repo" diff --check "$assignment" HEAD
git -C "$repo" diff --exit-code "$assignment" HEAD -- . ":(exclude)$role"
git -C "$repo" diff --exit-code "$code" "$reviewed" -- "$role/run.py" "$role/market_inputs.py" "$role/accounting.py" \
    "$role/verify.py" "$role/probes.py" "$role/inputs.json"
git -C "$repo" diff --exit-code "$reviewed" HEAD -- "$role/run.py" "$role/market_inputs.py" "$role/accounting.py" \
    "$role/verify.py" "$role/probes.py" "$role/inputs.json" "$role/output"
test -z "$(git -C "$repo" status --porcelain --untracked-files=all)"
printf 'PASS Git origin, chronology, scope and clean tree at %s\n' "$(git -C "$repo" rev-parse HEAD)"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' 0
"$python" -I -S -B "$repo/$hq/test_prepare.py"
"$python" -I -S -B "$repo/$hq/prepare.py" "$cache" "$scratch/input"
"$python" -I -S -B "$repo/$role/run.py" "$scratch/input" "$scratch/output"
"$python" -I -S -B "$here/independent.py" "$repo" "$scratch/input" "$scratch/output"
"$python" -I -S -B "$here/probe_cli.py" "$repo"
"$python" -I -S -B "$here/probe_account.py" "$repo"
"$python" -I -S -B "$here/probe_sources.py" "$repo" "$cache"
"$python" -I -S -B "$repo/$role/probes.py"
for published in fills.csv ledger.csv visible_ledger.csv coverage.csv status.json; do
    cmp "$repo/$role/output/$published" "$scratch/output/$published"
    printf 'PASS exact %s\n' "$published"
done
test -z "$(git -C "$repo" status --porcelain --untracked-files=all)"
