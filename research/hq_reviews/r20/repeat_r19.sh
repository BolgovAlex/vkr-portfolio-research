#!/bin/sh
# Запуск из корня репозитория в новый каталог вне рабочей копии
set -eu
mkdir "$1"
out=$(cd "$1" && pwd)
py=$2
py_lots=${3:-$2}
base=3a10cbb6ce77641b5bd4973550cb4a222263ed6e
hq=research/hq_reviews/r19
url=https://github.com/BolgovAlex/vkr-portfolio-research.git

verify_role() (
  role=$1
  rev=$2
  title=$3
  p=$hq/results/$role
  test "$(git rev-parse "HEAD:$p")" = "$(git rev-parse "$rev:$p")"
  # У Sol 2 проверяется отсутствие других изменений, у трех команд закреплен старый ROADMAP
  git init -q "$out/$role"
  cd "$out/$role"
  git remote add origin "$url"
  git config core.autocrlf false
  git fetch -q --no-tags --filter=blob:none origin "$rev"
  git show "$rev:$hq/sources.csv" > "$out/$role.sources"
  {
    printf '/%s\n' .gitignore AGENTS.md ROADMAP.md "$hq/README.md" "$hq/HQ_REVIEW_R19.md" "$hq/sources.csv" "$hq/REVIEW.md" "$p/"
    awk -F, -v title="$title" '$1 == title { print "/" $3 }' "$out/$role.sources"
  } | git sparse-checkout set --no-cone --stdin
  git checkout -q --detach "$rev"
  test ! -f .git/objects/info/alternates
  export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL='' PYTHONDONTWRITEBYTECODE=1
  test "$(git rev-parse HEAD)" = "$rev"
  test "$(git merge-base "$rev" "$base")" = "$base"
  git status --porcelain > "$out/$role.status"
  if test -s "$out/$role.status"; then cat "$out/$role.status"; exit 1; fi
  test -z "$(git diff --name-only "$base" HEAD -- . ":(exclude)$p")"
  git rev-parse HEAD "HEAD:$p"
  case "$role" in
    terra_a)
      "$py" -I -B "$p/coverage.py" --check
      "$py" -I -B "$p/negative_tests.py"
      "$py" -I -B "$p/independent_check.py"
      shasum -a 256 -c "$p/SHA256SUMS.txt" ;;
    terra_b)
      "$py" -B "$p/run_cash.py" --check
      "$py" -B "$p/test_cash.py"
      "$py" -B "$p/independent/verify_r19.py" > "$out/cash.txt"
      cmp "$out/cash.txt" "$p/independent/result.txt" ;;
    sol_1)
      "$py_lots" -I -B "$p/run.py" --root "$PWD" --check
      "$py_lots" -I -B "$p/review/review_independent.py" "$PWD" > "$out/lots.json"
      cmp "$out/lots.json" "$p/review/review_independent.json"
      "$py_lots" -I -B "$p/review/review_candidate.py" "$PWD" > "$out/lots.log"
      cmp "$out/lots.log" "$p/review/review_candidate.log" ;;
    sol_2)
      sh "$p/review/review_release.sh" "$PWD" 679bf5ec94913d4d767a917ba9f2fb7e7ece27b4 "$py" ;;
    astra)
      "$py" -I -S -B "$p/check.py" ;;
  esac
  git status --porcelain > "$out/$role.status"
  if test -s "$out/$role.status"; then cat "$out/$role.status"; exit 1; fi
  echo "$role PASS"
)
verify_role terra_a 40a05a6b030ba6dc1a200c1fee914c44c9cd29c1 'Terra A' > "$out/terra_a.log" 2>&1 & a=$!
verify_role terra_b aa84b8e1b267de50e3a8deb21339d8dd54be14fc 'Terra B' > "$out/terra_b.log" 2>&1 & b=$!
verify_role sol_1 00ccca0c0b4d8d580f96698f597f14a579a4adef 'Sol 1' > "$out/sol_1.log" 2>&1 & n=$!
verify_role sol_2 cdc4f2a8814b19282aec9bef512878272fa0db01 'Sol 2' > "$out/sol_2.log" 2>&1 & s=$!
verify_role astra 14c1c8bf02b8f573b7547b76440419eff3a79141 Astra > "$out/astra.log" 2>&1 & k=$!
err=0
for item in "terra_a:$a" "terra_b:$b" "sol_1:$n" "sol_2:$s" "astra:$k"; do
  tag=${item%:*}
  if wait "${item#*:}"; then tail -n 1 "$out/$tag.log"
  else echo "$tag STOP" >&2; tail -n 8 "$out/$tag.log" >&2; err=1; fi
done
exit "$err"
