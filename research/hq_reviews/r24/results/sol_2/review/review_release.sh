#!/bin/sh
set -eu

if [ "$#" -ne 3 ]; then
    printf '%s\n' 'Usage: sh review_release.sh REPO REVIEWED_COMMIT PYTHON' >&2
    exit 2
fi
repo=$1
reviewed=$2
py=$3
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$repo"
hq=research/hq_reviews/r24
role=$hq/results/sol_2
assignment=5a955206ba601a0da34e2921781e3841cddefc82
protocol=77053fd7a08d6b75e79a57a06be45e1cba4957c9
code=a19d4c3a326e1d0deec7f1f23f615ac91af9f0d0
test "$(git remote get-url origin)" = 'https://github.com/BolgovAlex/vkr-portfolio-research.git'
test ! -e .git/objects/info/alternates
test "$(git rev-parse "$protocol^")" = "$assignment"
test "$(git rev-parse "$code^")" = "$protocol"
git merge-base --is-ancestor "$code" "$reviewed"
git merge-base --is-ancestor "$reviewed" HEAD
git diff --check "$assignment" HEAD
git diff --exit-code "$assignment" HEAD -- . ":(exclude)$role"
git diff --exit-code "$protocol" HEAD -- "$role/PROTOCOL.md" "$role/input_pins.json"
git diff --exit-code "$code" HEAD -- "$role/*.py" ":(exclude)$role/review/*"
git diff --exit-code "$reviewed" HEAD -- "$role/output"
tree=$(git status --porcelain --untracked-files=all)
test -z "$tree"
printf 'PASS exact checkout %s, scope and clean tree\n' "$(git rev-parse HEAD)"

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' 0
"$py" -I -S -B "$hq/prepare.py" --out "$scratch/prepared"
"$py" -I -S -B "$role/run.py" "$scratch/prepared" "$scratch/out"
"$py" -I -S -B "$here/independent.py" "$PWD" "$scratch/prepared" "$scratch/out"
"$py" -I -S -B "$here/probes.py" "$PWD" "$scratch/prepared" "$scratch/out"
for file in controls.csv ledger.csv status.json; do
    cmp "$role/output/$file" "$scratch/out/$file"
    printf 'PASS exact %s\n' "$file"
done
tree=$(git status --porcelain --untracked-files=all)
test -z "$tree"
printf '%s\n' 'PASS clean tree after replay'
