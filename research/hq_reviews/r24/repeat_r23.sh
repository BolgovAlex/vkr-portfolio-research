#!/bin/sh
# Из корня репозитория, вне Git указать новый рабочий каталог и каталог трех ZIP
set -eu
mkdir "$1"
out=$(cd "$1" && pwd)
cache=$(cd "$2" && pwd)
py=$3
h=research/hq_reviews/r23
pin=research/hq_reviews/r24/inputs.json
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
  printf '/%s\n' AGENTS.md ROADMAP.md research/acceptance_criteria.md research/experiment_template.json "$h/README.md" "$h/review/RESULT.md" "$h/PLAN.md" "$h/HQ_REVIEW_R23.md" "$h/kit.csv" "$h/sources.csv" "$h/prepare.py" "$h/test_prepare.py" "$r/" | git sparse-checkout set --no-cone --stdin
  git checkout -q --detach "$rev"
  export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
  test "$(git rev-parse HEAD)" = "$rev"
  test ! -f .git/objects/info/alternates
  git rev-parse HEAD "HEAD:$r"
  "$py" --version
  w="$out/$role-work"
  mkdir "$w" "$w/cache"
  for symbol in AMZN MSFT INTC; do cp "$cache/$symbol.zip" "$w/cache/"; done
  run() { script=$1; shift; "$py" -I -S -B "$r/$script.py" "$@"; }
  if test "$role" != astra && test "$role" != sol_2; then
    "$py" -I -S -B "$h/test_prepare.py"
    "$py" -I -S -B "$h/prepare.py" "$w/cache" "$w/input"
  fi
  case "$role" in
    terra_a)
      run test_synthetic
      run test_parser
      run review_mutation
      run run "$w/input" "$w/output" "$w/cache"
      run review_scan "$w"
      for file in coverage.csv summary.csv source_receipts.json stops.json; do
        cmp "$w/output/$file" "$r/$file"
      done ;;
    terra_b)
      run run "$w/input" "$w/output" > "$w/run.log"
      cmp "$w/run.log" "$r/second_attempt/second_run.stdout"
      for file in fills.csv costs.csv summary.json; do
        cmp "$w/output/$file" "$r/second_attempt/$file"
      done
      run synthetic_test > "$w/synthetic.json"
      "$py" -I -S -B -c 'import json,sys; assert json.load(open(sys.argv[1]))==json.load(open(sys.argv[2]))["report"]' "$w/synthetic.json" "$r/synthetic_fourth_attempt.json"
      run synthetic_history_check > "$w/history.json"
      cmp "$w/history.json" "$r/synthetic_history.json"
      run independent_review "$w/input" > "$w/review.json"
      cmp "$w/review.json" "$r/independent_review.json" ;;
    sol_1)
      run verify inputs "$PWD" "$w/cache" "$w/input"
      run test_run -v
      run run "$w/input" "$w/output"
      run verify outputs "$w/input" "$w/output" --published "$r/output"
      run review/oracle "$w/input" "$w/output" "$r/manifest.json" ;;
    sol_2)
      sh "$r/review/review_release.sh" "$PWD" 653e0fd607fbb01e6d5915efe11ebd914b3cddeb "$py" "$w/cache"
      run verify repeat "$w/cache" "$r/output" ;;
    astra) run verify --cache "$w/cache" ;;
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
  else echo "$tag STOP" >&2; tail -n 6 "$out/$tag.log" | cut -c1-170 >&2; err=1; fi
done < "$out/jobs"
exit "$err"
