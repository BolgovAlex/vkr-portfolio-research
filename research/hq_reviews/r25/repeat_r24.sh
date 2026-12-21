#!/bin/sh
# Из корня репозитория. Первый аргумент - новый каталог, второй - Python
set -eu
mkdir "$1"
out=$(cd "$1" && pwd)
py=$2
h=research/hq_reviews/r24
pin=research/hq_reviews/r25/inputs.json
url=https://github.com/BolgovAlex/vkr-portfolio-research.git
role_check() (
  role=$1
  rev=$("$py" -I -S -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["trees"][sys.argv[2]]["commit"])' "$pin" "$role")
  r=$h/results/$role
  git init -q "$out/$role"
  cd "$out/$role"
  git remote add origin "$url"
  git config core.autocrlf false
  git fetch -q --no-tags --filter=blob:none origin "$rev"
  git show "$rev:$h/sparse.txt" | git sparse-checkout set --no-cone --stdin
  git checkout -q --detach "$rev"
  export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
  test "$(git rev-parse HEAD)" = "$rev"
  test ! -f .git/objects/info/alternates
  git rev-parse HEAD "HEAD:$r"
  "$py" --version
  w="$out/$role-work"
  mkdir "$w"
  run() { script=$1; shift; "$py" -I -S -B "$r/$script.py" "$@"; }
  "$py" -I -S -B "$h/test_prepare.py"
  "$py" -I -S -B "$h/prepare.py"
  case "$role" in
    terra_a)
      run test_math
      run test_pools
      run test_sources
      run review_mutation
      run run "$h/inputs" "$w/out"
      run review_scan "$w/out"
      for file in orders_audit.csv positions_audit.csv accounts_audit.csv pools.csv controls.csv summary.csv input_hashes.json stops.json; do
        cmp "$w/out/$file" "$r/$file"
      done ;;
    terra_b)
      run run "$h/inputs" "$w/out" > "$w/run.log"
      cmp "$w/run.log" "$r/second_attempt/second_run.stdout"
      for file in controls.csv costs.csv independent.csv position_totals.csv witnesses.csv summary.json; do
        cmp "$w/out/$file" "$r/second_attempt/$file"
      done
      run synthetic_test > "$w/synthetic.json"
      "$py" -I -S -B -c 'import json,sys; assert json.load(open(sys.argv[1]))==json.load(open(sys.argv[2]))["report"]' "$w/synthetic.json" "$r/synthetic_second_attempt.json"
      run independent_review "$h/inputs" > "$w/review.json"
      cmp "$w/review.json" "$r/independent_review.json" ;;
    sol_1)
      run verify inputs "$PWD"
      run test_run -v
      run run "$h/inputs" "$w/out"
      run verify outputs "$w/out" --published "$r/output"
      run review/independent "$h/inputs" "$w/out" "$r" ;;
    sol_2)
      sh "$r/review/review_release.sh" "$PWD" 09b535e6b669cdb604804bf5f91aa8055b124f39 "$py"
      run verify repeat "$r/output" ;;
    astra)
      run verify > "$w/review.log"
      cmp "$w/review.log" "$r/checks/verification.log" ;;
    *) exit 2 ;;
  esac
  test -z "$(git status --porcelain --untracked-files=all)"
  echo "$role PASS $rev"
)
for role in terra_a terra_b sol_1 sol_2 astra; do
  role_check "$role" > "$out/$role.log" 2>&1 &
  echo "$role $!" >> "$out/jobs"
done
err=0
while read -r tag pid; do
  if wait "$pid"; then tail -n 1 "$out/$tag.log"
  else echo "$tag STOP" >&2; tail -n 6 "$out/$tag.log" | cut -c1-180 >&2; err=1; fi
done < "$out/jobs"
exit "$err"
