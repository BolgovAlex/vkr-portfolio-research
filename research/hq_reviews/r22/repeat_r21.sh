#!/bin/sh
# Из корня принятой сборки. Выходной каталог должен быть новым и вне репозитория
set -eu
mkdir "$1"
out=$(cd "$1" && pwd)
py=$2
py_m=${3:-$2}
hq=research/hq_reviews/r21
old=research/hq_reviews/r20
lock=research/hq_reviews/r22/inputs.json
base=a4bf36e469be70b011ec177a6ce06bb5e0c2e7b1
url=https://github.com/BolgovAlex/vkr-portfolio-research.git

verify_role() (
  role=$1
  rev=$("$py" -I -S -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["trees"][sys.argv[2]]["commit"])' "$lock" "$role")
  p=$hq/results/$role
  work=$out/$role-work
  mkdir "$work"
  test "$(git rev-parse "HEAD:$p")" = "$(git rev-parse "$rev:$p")"
  git init -q "$out/$role"
  cd "$out/$role"
  git remote add origin "$url"
  git config core.autocrlf false
  git fetch -q --no-tags --filter=blob:none origin "$rev"
  {
    printf '/%s\n' .gitignore AGENTS.md ROADMAP.md "$hq/HQ_REVIEW_R21.md" "$hq/PLAN.md" "$hq/market/manifest.csv" "$old/prefix_files.csv" "$p/"
    case "$role" in
      astra|sol_1)
        stems='balances instruments expected_daily expected_targets'
        market='marks.csv forecast.json'
        if test "$role" = astra; then
          stems="$stems calendar"
          printf '/%s\n' S09_M4/METHOD.md "$old/prefix_inputs.json"
          for model in H B; do
            for day in 2019-12-31 2020-01-31; do printf '/S09_M4/certificates/%s_%s.json\n' "$model" "$day"; done
          done
        else
          stems="$stems markowitz_evidence"
          printf '/%s\n' research/acceptance_criteria.md research/hq_reviews/r16/kkt.py "$hq/README.md" "$old/prefix/m_certificates.json"
          for f in PROTOCOL.md README.md sources.py certificate.py; do printf '/research/mop_dynamic_policy/markowitz_kkt_n3/%s\n' "$f"; done
        fi ;;
      terra_a) stems='archive_orders calendar archive_fills'; market='marks.csv closes.csv' ;;
      terra_b) stems='calendar archive_fills'; market=events.csv; printf '/%s\n' "$hq/all_events.csv" ;;
      sol_2)
        stems='calendar archive_fills archive_orders balances expected_cost expected_daily instruments'
        market='marks.csv closes.csv events.csv'
        printf '/%s\n' "$hq/all_events.csv" "$hq/market_inputs.json" "$hq/postings.py" "$old/results/sol_2/run.py" ;;
    esac
    for name in $stems; do printf '/%s/prefix/%s.csv\n' "$old" "$name"; done
    for day in 2019-12-31 2020-01-31; do
      for f in $market; do printf '/%s/market/%s/%s\n' "$hq" "$day" "$f"; done
    done
  } | git sparse-checkout set --no-cone --stdin
  git checkout -q --detach "$rev"
  test ! -f .git/objects/info/alternates
  export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL='' PYTHONDONTWRITEBYTECODE=1
  test "$(git rev-parse HEAD)" = "$rev"
  test "$(git merge-base "$rev" "$base")" = "$base"
  git diff --exit-code "$base" HEAD -- . ":(exclude)$p"
  test "$role" != sol_1 || py=$py_m
  git rev-parse HEAD "HEAD:$p"
  "$py" --version
  run() { script=$1; shift; "$py" -I -S -B "$p/$script.py" "$@"; }
  case "$role" in
    terra_a)
      run prepare "$PWD" "$work/input"
      run run "$work/input" "$work/out"
      cmp "$work/out/fills.csv" "$p/first_answer/fills.csv"
      run independent_check "$work/input" "$work/out"
      run synthetic_tests
      set -- "$p/first_answer/fills.csv" "$old/prefix/archive_fills.csv"
      run compare "$@" "$work/comparison"
      run independent_comparison "$@" "$work/comparison"
      run compare_tests "$@"
      shasum -a 256 -c "$p/SHA256SUMS.txt" ;;
    terra_b)
      run prepare "$work/input"
      run run "$work/input" "$work/full"
      run prepare_prefix "$work/input" "$work/part"
      test ! -e "$work/part/market/2020-01-31"
      run run "$work/part" "$work/prefix"
      for f in events.csv open_rights.csv rights_diagnostics.csv summary.json; do
        cmp "$work/full/$f" "$p/archive/$f"
        cmp "$work/prefix/$f" "$p/prefix/$f"
      done
      run compare "$work/full/events.csv" "$hq/all_events.csv"
      run test_prepare
      run test_prefix
      run test_run
      run review > "$work/review.txt"
      cmp "$work/review.txt" "$p/review_result.txt" ;;
    sol_1)
      run prepare "$PWD" "$work/input"
      for day in 2019-12-31 2020-01-31; do run run "$work/input/$day" "$work/$day"; done
      run check "$PWD" "$work"
      run test_run "$work/input" -v
      run review/prepare_isolation "$PWD" "$work/input"
      run review/check_tamper "$PWD" "$work"
      run review/review_arithmetic "$PWD" "$work" > "$work/arithmetic.log"
      cmp "$work/arithmetic.log" "$p/review/arithmetic.log" ;;
    sol_2) sh "$p/review/review_release.sh" "$PWD" c701023c3a279c25af727d48c8ecb84e1955d768 "$py" ;;
    astra) run check ;;
  esac
  git status --porcelain > "$out/$role.status"
  test ! -s "$out/$role.status"
  echo "$role PASS"
)
verify_role terra_a > "$out/terra_a.log" 2>&1 & a=$!
verify_role terra_b > "$out/terra_b.log" 2>&1 & b=$!
verify_role sol_1 > "$out/sol_1.log" 2>&1 & n=$!
verify_role sol_2 > "$out/sol_2.log" 2>&1 & s=$!
verify_role astra > "$out/astra.log" 2>&1 & k=$!
err=0
for item in "terra_a:$a" "terra_b:$b" "sol_1:$n" "sol_2:$s" "astra:$k"; do
  tag=${item%:*}
  if wait "${item#*:}"; then tail -n 1 "$out/$tag.log"
  else echo "$tag STOP" >&2; tail -n 7 "$out/$tag.log" | cut -c1-230 >&2; err=1; fi
done
exit "$err"
