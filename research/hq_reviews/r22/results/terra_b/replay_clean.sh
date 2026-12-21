#!/bin/sh
# Повтор R22 Terra B на опубликованном SHA из новой копии GitHub
set -eu

if [ "$#" -ne 1 ] || [ "${#1}" -ne 40 ]; then
    printf '%s\n' 'Нужен полный SHA опубликованного коммита' >&2
    exit 2
fi
case "$1" in *[!0-9a-f]*) printf '%s\n' 'Некорректный SHA' >&2; exit 2;; esac
R22_COMMIT=$1
R22_TEMP=$(mktemp -d "${TMPDIR:-/tmp}/terra-b-r22-clean.XXXXXX")
trap 'rm -rf "$R22_TEMP"' EXIT HUP INT TERM
R22_REPO="$R22_TEMP/repo"
GIT_TERMINAL_PROMPT=0 git clone --quiet --filter=blob:none --no-checkout --single-branch \
    --branch research/terra-b-r22 https://github.com/BolgovAlex/vkr-portfolio-research.git "$R22_REPO"
git -C "$R22_REPO" sparse-checkout init --no-cone
cat > "$R22_REPO/.git/info/sparse-checkout" <<'PATTERNS'
/research/hq_reviews/r20/prefix/calendar.csv
/research/hq_reviews/r20/prefix/archive_orders.csv
/research/hq_reviews/r20/prefix/archive_fills.csv
/research/hq_reviews/r21/market/2019-12-31/events.csv
/research/hq_reviews/r21/market/2020-01-31/events.csv
/research/hq_reviews/r22/HQ_REVIEW_R22.md
/research/hq_reviews/r22/PLAN.md
/research/hq_reviews/r22/prepare.py
/research/hq_reviews/r22/packets.py
/research/hq_reviews/r22/kit.csv
/research/hq_reviews/r22/results/terra_b/
PATTERNS
git -C "$R22_REPO" checkout --quiet --detach "$R22_COMMIT"
test "$(git -C "$R22_REPO" rev-parse HEAD)" = "$R22_COMMIT"
cd "$R22_REPO"
R22_PART=research/hq_reviews/r22/results/terra_b

# Результаты формируются до материализации эталона R21
test ! -e research/hq_reviews/r21/results/terra_b/archive/events.csv
test ! -e research/hq_reviews/r21/results/terra_b/prefix/events.csv
for R22_SCOPE in prefix full; do
    python3 -I -B research/hq_reviews/r22/prepare.py terra_b "$R22_TEMP/input-$R22_SCOPE" > "$R22_TEMP/$R22_SCOPE-prepare.stdout"
    cmp "$R22_TEMP/$R22_SCOPE-prepare.stdout" "$R22_PART/fourth_attempt/${R22_SCOPE}_prepare.stdout"
    if [ "$R22_SCOPE" = prefix ]; then
        rm -rf "$R22_TEMP/input-$R22_SCOPE/full"
        test ! -e "$R22_TEMP/input-$R22_SCOPE/prefix/market/2020-01-31"
    else
        rm -rf "$R22_TEMP/input-$R22_SCOPE/prefix"
    fi
    python3 -I -B "$R22_PART/run.py" "$R22_TEMP/input-$R22_SCOPE/$R22_SCOPE" "$R22_TEMP/$R22_SCOPE" > "$R22_TEMP/$R22_SCOPE-run.stdout"
    cmp "$R22_TEMP/$R22_SCOPE-run.stdout" "$R22_PART/fourth_attempt/${R22_SCOPE}_run.stdout"
    for R22_FILE in events.csv open_rights.csv rights_diagnostics.csv summary.json; do
        cmp "$R22_TEMP/$R22_SCOPE/$R22_FILE" "$R22_PART/fourth_attempt/$R22_SCOPE/$R22_FILE"
    done
done
python3 -I -B "$R22_PART/synthetic_test.py" > "$R22_TEMP/synthetic.json"
python3 -I -B - "$R22_TEMP/synthetic.json" "$R22_PART/synthetic_third_attempt.json" <<'PY'
import json
import sys
with open(sys.argv[1], encoding='utf-8') as left, open(sys.argv[2], encoding='utf-8') as right:
    assert json.load(left) == json.load(right)['report']
PY
python3 -I -B "$R22_PART/independent_review.py" > "$R22_TEMP/independent-review.json"
cmp "$R22_TEMP/independent-review.json" "$R22_PART/independent_review.json"

# Сравнение с R21 только после построения обоих независимых выходов
cat >> .git/info/sparse-checkout <<'PATTERNS'
/research/hq_reviews/r21/results/terra_b/archive/events.csv
/research/hq_reviews/r21/results/terra_b/archive/open_rights.csv
/research/hq_reviews/r21/results/terra_b/prefix/events.csv
/research/hq_reviews/r21/results/terra_b/prefix/open_rights.csv
PATTERNS
git read-tree -mu HEAD
python3 -I -B "$R22_PART/compare.py" "$R22_TEMP/prefix" research/hq_reviews/r21/results/terra_b/prefix > "$R22_TEMP/comparison-prefix.json"
python3 -I -B "$R22_PART/compare.py" "$R22_TEMP/full" research/hq_reviews/r21/results/terra_b/archive > "$R22_TEMP/comparison-full.json"
cmp "$R22_TEMP/comparison-prefix.json" "$R22_PART/comparison_prefix.json"
cmp "$R22_TEMP/comparison-full.json" "$R22_PART/comparison_full.json"
test -z "$(git status --porcelain --untracked-files=normal)"
printf 'PASS commit=%s\n' "$R22_COMMIT"
python3 --version
printf '%s\n' 'prefix=21/9 full=24/6 comparison=PASS synthetic=PASS independent_review=PASS working_tree=clean'
