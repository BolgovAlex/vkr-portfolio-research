#!/bin/sh
# Проверка опубликованной ревизии в новой GitHub-копии
set -eu

if [ "$#" -ne 1 ] || [ "${#1}" -ne 40 ]; then
    printf '%s\n' 'Нужен полный SHA опубликованного коммита' >&2
    exit 2
fi
case "$1" in *[!0-9a-f]*) printf '%s\n' 'Некорректный SHA' >&2; exit 2;; esac
R23_COMMIT=$1
R23_PYTHON=${R23_PYTHON:-python3}
"$R23_PYTHON" -I -S -B -c 'import sys; assert sys.version_info >= (3, 10), "Python 3.10+ required"'
R23_TEMP=$(mktemp -d "${TMPDIR:-/tmp}/terra-b-r23-clean.XXXXXX")
trap 'rm -rf "$R23_TEMP"' EXIT HUP INT TERM
R23_REPO="$R23_TEMP/repo"
GIT_TERMINAL_PROMPT=0 git clone --quiet --filter=blob:none --no-checkout --single-branch \
    --branch research/r23-terra_b https://github.com/BolgovAlex/vkr-portfolio-research.git "$R23_REPO"
git -C "$R23_REPO" sparse-checkout init --no-cone
cat > "$R23_REPO/.git/info/sparse-checkout" <<'PATTERNS'
/research/hq_reviews/r23/HQ_REVIEW_R23.md
/research/hq_reviews/r23/PLAN.md
/research/hq_reviews/r23/sources.csv
/research/hq_reviews/r23/kit.csv
/research/hq_reviews/r23/prepare.py
/research/hq_reviews/r23/test_prepare.py
/research/hq_reviews/r23/results/terra_b/
PATTERNS
git -C "$R23_REPO" checkout --quiet --detach "$R23_COMMIT"
test "$(git -C "$R23_REPO" rev-parse HEAD)" = "$R23_COMMIT"
cd "$R23_REPO"
R23_PART=research/hq_reviews/r23/results/terra_b

"$R23_PYTHON" -I -S -B research/hq_reviews/r23/test_prepare.py > "$R23_TEMP/test-prepare.log" 2>&1
"$R23_PYTHON" -I -S -B research/hq_reviews/r23/prepare.py "$R23_TEMP/cache" "$R23_TEMP/input" --download > "$R23_TEMP/prepare.log"
"$R23_PYTHON" -I -S -B "$R23_PART/run.py" "$R23_TEMP/input" "$R23_TEMP/output" > "$R23_TEMP/run.stdout"
for R23_FILE in fills.csv costs.csv summary.json; do
    cmp "$R23_TEMP/output/$R23_FILE" "$R23_PART/second_attempt/$R23_FILE"
done
cmp "$R23_TEMP/run.stdout" "$R23_PART/second_attempt/second_run.stdout"
"$R23_PYTHON" -I -S -B "$R23_PART/synthetic_test.py" > "$R23_TEMP/synthetic.json"
"$R23_PYTHON" -I -S -B - "$R23_TEMP/synthetic.json" "$R23_PART/synthetic_fourth_attempt.json" <<'PY'
import json
import sys
with open(sys.argv[1], encoding='utf-8') as left, open(sys.argv[2], encoding='utf-8') as right:
    assert json.load(left) == json.load(right)['report']
PY
"$R23_PYTHON" -I -S -B "$R23_PART/synthetic_history_check.py" > "$R23_TEMP/synthetic-history.json"
cmp "$R23_TEMP/synthetic-history.json" "$R23_PART/synthetic_history.json"
"$R23_PYTHON" -I -S -B "$R23_PART/independent_review.py" "$R23_TEMP/input" > "$R23_TEMP/review.json"
cmp "$R23_TEMP/review.json" "$R23_PART/independent_review.json"
test -z "$(git status --porcelain --untracked-files=normal)"
printf 'PASS commit=%s\n' "$R23_COMMIT"
"$R23_PYTHON" --version
printf '%s\n' 'sources=3 snapshots=108 cases=2592 comparison=PASS synthetic=PASS independent_review=PASS working_tree=clean'
