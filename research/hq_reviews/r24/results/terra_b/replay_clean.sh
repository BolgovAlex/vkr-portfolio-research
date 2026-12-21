#!/bin/sh
# Проверка опубликованной ревизии в новой GitHub-копии
set -eu

if [ "$#" -ne 1 ] || [ "${#1}" -ne 40 ]; then
    printf '%s\n' 'Нужен полный SHA опубликованного коммита' >&2
    exit 2
fi
case "$1" in *[!0-9a-f]*) printf '%s\n' 'Некорректный SHA' >&2; exit 2;; esac
R24_COMMIT=$1
R24_PYTHON=${R24_PYTHON:-python3}
"$R24_PYTHON" -I -S -B -c 'import sys; assert sys.version_info >= (3, 9), "Python 3.9+ required"'
R24_TEMP=$(mktemp -d "${TMPDIR:-/tmp}/terra-b-r24-clean.XXXXXX")
trap 'rm -rf "$R24_TEMP"' EXIT HUP INT TERM
R24_REPO="$R24_TEMP/repo"
GIT_TERMINAL_PROMPT=0 git clone --quiet --filter=blob:none --no-checkout --single-branch \
    --branch research/r24-terra_b https://github.com/BolgovAlex/vkr-portfolio-research.git "$R24_REPO"
git -C "$R24_REPO" sparse-checkout init --no-cone
cat > "$R24_REPO/.git/info/sparse-checkout" <<'PATTERNS'
/research/hq_reviews/r20/prefix/archive_orders.csv
/research/hq_reviews/r21/market/2019-12-31/closes.csv
/research/hq_reviews/r21/market/2020-01-31/closes.csv
/research/hq_reviews/r22/results/terra_a/first_answer/full/fills.csv
/research/hq_reviews/r22/results/terra_a/first_answer/full/expected_cost.csv
/research/hq_reviews/r22/results/sol_2/output/full/holdings.csv
/research/hq_reviews/r22/results/sol_2/output/full/state.csv
/research/hq_reviews/r22/results/sol_2/output/full/expected_daily.csv
/research/hq_reviews/r23/cash.csv
/research/hq_reviews/r24/HQ_REVIEW_R24.md
/research/hq_reviews/r24/PLAN.md
/research/hq_reviews/r24/prepare.py
/research/hq_reviews/r24/test_prepare.py
/research/hq_reviews/r24/inputs/
/research/hq_reviews/r24/results/terra_b/
PATTERNS
git -C "$R24_REPO" checkout --quiet --detach "$R24_COMMIT"
test "$(git -C "$R24_REPO" rev-parse HEAD)" = "$R24_COMMIT"
cd "$R24_REPO"
R24_PART=research/hq_reviews/r24/results/terra_b

"$R24_PYTHON" -I -S -B research/hq_reviews/r24/test_prepare.py > "$R24_TEMP/test-prepare.log" 2>&1
"$R24_PYTHON" -I -S -B research/hq_reviews/r24/prepare.py > "$R24_TEMP/prepare.log"
"$R24_PYTHON" -I -B "$R24_PART/run.py" research/hq_reviews/r24/inputs "$R24_TEMP/output" > "$R24_TEMP/run.stdout"
for R24_FILE in controls.csv costs.csv independent.csv position_totals.csv witnesses.csv summary.json; do
    cmp "$R24_TEMP/output/$R24_FILE" "$R24_PART/second_attempt/$R24_FILE"
done
cmp "$R24_TEMP/run.stdout" "$R24_PART/second_attempt/second_run.stdout"
"$R24_PYTHON" -I -B "$R24_PART/synthetic_test.py" > "$R24_TEMP/synthetic.json"
"$R24_PYTHON" -I -B - "$R24_TEMP/synthetic.json" "$R24_PART/synthetic_second_attempt.json" <<'PY'
import json
import sys
with open(sys.argv[1], encoding='utf-8') as left, open(sys.argv[2], encoding='utf-8') as right:
    assert json.load(left) == json.load(right)['report']
PY
"$R24_PYTHON" -I -B "$R24_PART/independent_review.py" research/hq_reviews/r24/inputs > "$R24_TEMP/review.json"
cmp "$R24_TEMP/review.json" "$R24_PART/independent_review.json"
test -z "$(git status --porcelain --untracked-files=normal)"
printf 'PASS commit=%s\n' "$R24_COMMIT"
"$R24_PYTHON" --version
printf '%s\n' 'controls=670 costs=60 independent=60 witnesses=840 synthetic=PASS independent_review=PASS working_tree=clean'
