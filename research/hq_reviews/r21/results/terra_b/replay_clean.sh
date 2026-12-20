#!/bin/sh
# Повтор только разрешенных входов из новой копии опубликованной ветки
set -eu

if [ "$#" -ne 1 ] || [ "${#1}" -ne 40 ]; then
    printf '%s\n' 'Нужен полный SHA опубликованного коммита' >&2
    exit 2
fi
case "$1" in *[!0-9a-f]*) printf '%s\n' 'Некорректный SHA' >&2; exit 2;; esac
R21_COMMIT=$1
R21_TEMP=$(mktemp -d "${TMPDIR:-/tmp}/terra-b-r21-clean.XXXXXX")
trap 'rm -rf "$R21_TEMP"' EXIT HUP INT TERM
R21_REPO="$R21_TEMP/repo"
GIT_TERMINAL_PROMPT=0 git clone --quiet --filter=blob:none --no-checkout --single-branch \
    --branch research/terra-b-r21 https://github.com/BolgovAlex/vkr-portfolio-research.git "$R21_REPO"
git -C "$R21_REPO" sparse-checkout init --no-cone
cat > "$R21_REPO/.git/info/sparse-checkout" <<'PATTERNS'
/research/hq_reviews/r20/prefix/calendar.csv
/research/hq_reviews/r20/prefix/archive_fills.csv
/research/hq_reviews/r20/prefix_files.csv
/research/hq_reviews/r21/HQ_REVIEW_R21.md
/research/hq_reviews/r21/PLAN.md
/research/hq_reviews/r21/market/manifest.csv
/research/hq_reviews/r21/market/2019-12-31/events.csv
/research/hq_reviews/r21/market/2020-01-31/events.csv
/research/hq_reviews/r21/results/terra_b/
PATTERNS
git -C "$R21_REPO" checkout --quiet --detach "$R21_COMMIT"
test "$(git -C "$R21_REPO" rev-parse HEAD)" = "$R21_COMMIT"
cd "$R21_REPO"
R21_PART=research/hq_reviews/r21/results/terra_b

# Результат и физический префикс формируются до открытия штабного эталона
test ! -e research/hq_reviews/r21/all_events.csv
python3 -I -B "$R21_PART/prepare.py" "$R21_TEMP/input" > "$R21_TEMP/prepare.json"
cmp "$R21_TEMP/prepare.json" "$R21_PART/archive/prepare_receipt.json"
python3 -I -B "$R21_PART/run.py" "$R21_TEMP/input" "$R21_TEMP/full" > "$R21_TEMP/full-run.json"
python3 -I -B "$R21_PART/prepare_prefix.py" "$R21_TEMP/input" "$R21_TEMP/prefix-input" > "$R21_TEMP/prefix-prepare.json"
test ! -e "$R21_TEMP/prefix-input/market/2020-01-31"
cmp "$R21_TEMP/prefix-prepare.json" "$R21_PART/prefix/prepare_receipt.json"
python3 -I -B "$R21_PART/run.py" "$R21_TEMP/prefix-input" "$R21_TEMP/prefix" > "$R21_TEMP/prefix-run.json"
for R21_FILE in events.csv open_rights.csv rights_diagnostics.csv summary.json; do
    cmp "$R21_TEMP/full/$R21_FILE" "$R21_PART/archive/$R21_FILE"
    cmp "$R21_TEMP/prefix/$R21_FILE" "$R21_PART/prefix/$R21_FILE"
done
python3 -I -B "$R21_PART/test_prepare.py" > "$R21_TEMP/test-prepare.json"
cmp "$R21_TEMP/test-prepare.json" "$R21_PART/prepare_controls.json"
python3 -I -B "$R21_PART/test_prefix.py" > "$R21_TEMP/test-prefix.json"
cmp "$R21_TEMP/test-prefix.json" "$R21_PART/prefix_controls.json"
# Эталон появляется только после независимого расчета
printf '%s\n' '/research/hq_reviews/r21/all_events.csv' >> .git/info/sparse-checkout
git read-tree -mu HEAD
python3 -I -B "$R21_PART/compare.py" "$R21_TEMP/full/events.csv" \
    research/hq_reviews/r21/all_events.csv > "$R21_TEMP/comparison.json"
cmp "$R21_TEMP/comparison.json" "$R21_PART/archive/comparison.json"
python3 -I -B "$R21_PART/test_run.py" > "$R21_TEMP/test-run.json"
python3 -I -B - "$R21_TEMP/test-run.json" "$R21_PART/negative_controls.json" <<'PY'
import json
import sys
with open(sys.argv[1], encoding='utf-8') as left, open(sys.argv[2], encoding='utf-8') as right:
    assert json.load(left) == json.load(right)
PY
python3 -I -B "$R21_PART/review.py" > "$R21_TEMP/review.txt"
cmp "$R21_TEMP/review.txt" "$R21_PART/review_result.txt"
test -z "$(git status --porcelain --untracked-files=normal)"
printf 'PASS commit=%s\n' "$R21_COMMIT"
python3 --version
printf '%s\n' 'archive=24 prefix=21 open_archive=6 open_prefix=9 comparison=24/24 review=18'
printf '%s\n' 'tests=prepare,prefix,negative_controls,independent_review working_tree=clean'
