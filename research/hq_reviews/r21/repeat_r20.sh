#!/bin/sh
# Из корня репозитория, первый аргумент - новый каталог вне проекта
set -eu
mkdir "$1"
out=$(cd "$1" && pwd)
py=$2
py_lots=${3:-$2}
base=908fab4ccc6e0c4f2e26636b59968602659f3984
hq=research/hq_reviews/r20
url=https://github.com/BolgovAlex/vkr-portfolio-research.git

verify_role() (
  role=$1
  rev=$2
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
    printf '/%s\n' .gitignore AGENTS.md ROADMAP.md research/acceptance_criteria.md "$hq/README.md" "$hq/HQ_REVIEW_R20.md" "$hq/PROTOCOL.md" "$hq/PREFIX.md" "$hq/prefix_inputs.json" "$hq/prefix_files.csv" "$hq/role.py" "$p/"
    case "$role" in
      astra)
        stems='instruments balances kelly_evidence markowitz_evidence expected_targets'
        printf '/%s\n' research/hq_reviews/r19/results/sol_1/PROTOCOL.md "$hq/prefix/m_certificates.json"
        for model in B H; do
          for day in 2019-12-31 2020-01-31; do printf '/S09_M4/certificates/%s_%s.json\n' "$model" "$day"; done
        done ;;
      terra_a) stems='archive_fills archive_orders expected_cost' ;;
      terra_b) stems='calendar overnight rights expected_events' ;;
      sol_1) stems='instruments balances expected_targets expected_orders' ;;
      sol_2) stems='calendar archive_fills expected_cost expected_events expected_daily marks' ;;
    esac
    for name in $stems; do printf '/%s/prefix/%s.csv\n' "$hq" "$name"; done
  } | git sparse-checkout set --no-cone --stdin
  git checkout -q --detach "$rev"
  test ! -f .git/objects/info/alternates
  export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL='' PYTHONDONTWRITEBYTECODE=1
  test "$(git rev-parse HEAD)" = "$rev"
  test "$(git merge-base "$rev" "$base")" = "$base"
  git diff --exit-code "$base" HEAD -- . ":(exclude)$p"
  test -z "$(git status --porcelain)"
  git rev-parse HEAD "HEAD:$p"
  if test "$role" = sol_1; then py=$py_lots; fi
  "$py" -V
  if test "$role" != sol_2; then
    "$py" -I -S -B "$hq/role.py" prepare "$role" "$work/input"
    "$py" -I -B "$p/run.py" "$work/input" "$work/output"
    "$py" -I -S -B "$hq/role.py" check "$role" "$work/output"
  fi
  case "$role" in
    terra_a)
      "$py" -I -B "$p/synthetic_tests.py"
      "$py" -I -B "$p/independent_check.py" "$work/input" "$work/output/expected_cost.csv"
      shasum -a 256 -c "$p/SHA256SUMS.txt" ;;
    terra_b)
      "$py" -I -B "$p/test_run.py"
      "$py" -I -B "$p/independent/verify_r20.py" > "$work/events.txt"
      cmp "$work/events.txt" "$p/independent/result.txt" ;;
    sol_1)
      cmp "$work/output/expected_orders.csv" "$p/output/expected_orders.csv"
      "$py" -I -B "$p/test_run.py"
      "$py" -I -B "$p/review/review_cash_oracle.py" "$PWD" > "$work/cash.log"
      cmp "$work/cash.log" "$p/review/cash_oracle.log" ;;
    sol_2)
      sh "$p/review/review_release.sh" "$PWD" d11d2d77b09b1f33011512833da3721a85af23d6 "$py" ;;
    astra)
      "$py" -I -S -B "$p/check.py"
      cmp "$work/output/expected_targets.csv" "$p/expected_targets.csv" ;;
  esac
  git status --porcelain > "$out/$role.status"
  test ! -s "$out/$role.status"
  echo "$role PASS"
)
verify_role terra_a 83e173d43f321330623aa2f96c5cbd386b72cef8 > "$out/terra_a.log" 2>&1 & a=$!
verify_role terra_b 894e90229d33a9e50987e8adfe48971e388bffca > "$out/terra_b.log" 2>&1 & b=$!
verify_role sol_1 d4de124f0e72f10884735918a0bf6bb6dff74421 > "$out/sol_1.log" 2>&1 & n=$!
verify_role sol_2 fe1368a5f6f4793726c5b2cb1a3463f856bc081a > "$out/sol_2.log" 2>&1 & s=$!
verify_role astra 93bb04b249c0637d168f2df85d7a71bf2f456f03 > "$out/astra.log" 2>&1 & k=$!
err=0
for item in "terra_a:$a" "terra_b:$b" "sol_1:$n" "sol_2:$s" "astra:$k"; do
  tag=${item%:*}
  if wait "${item#*:}"; then tail -n 1 "$out/$tag.log"
  else echo "$tag STOP" >&2; tail -n 8 "$out/$tag.log" >&2; err=1; fi
done
exit "$err"
