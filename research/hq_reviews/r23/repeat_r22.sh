#!/bin/sh
# Чистые копии по исходным SHA. Только явный режим identical повторяет поиски на архиве
set -eu
mkdir "$1"
out=$(cd "$1" && pwd)
py=$2
py_m=$3
py_k=$4
mode=${5:-proofs}
case "$mode" in proofs|identical) ;; *) exit 2 ;; esac
h=research/hq_reviews
z=$h/r22
lock=$h/r23/inputs.json
base=c2643fa66bf20102c2f48ac7d2e881f3252ba2bf
url=https://github.com/BolgovAlex/vkr-portfolio-research.git

verify_role() (
  role=$1
  rev=$("$py" -I -S -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["trees"][sys.argv[2]]["commit"])' "$lock" "$role")
  p=$z/results/$role
  w=$out/$role-work
  mkdir "$w"
  test "$(git rev-parse "HEAD:$p")" = "$(git rev-parse "$rev:$p")"
  git init -q "$out/$role"
  cd "$out/$role"
  git remote add origin "$url"
  git config core.autocrlf false
  git fetch -q --no-tags --filter=blob:none origin "$rev"
  {
    printf '/%s\n' .gitignore AGENTS.md ROADMAP.md "$z/HQ_REVIEW_R22.md" "$z/PLAN.md" "$z/README.md" "$z/prepare.py" "$z/packets.py" "$z/kit.csv" "$p/"
    case "$role" in
      astra|sol_1)
        printf '/%s\n' "$h/r21/results/sol_2/output/prefix/state.csv" "$h/r21/results/sol_2/output/prefix/holdings.csv"
        market='marks.csv forecast.json'
        if test "$role" = astra; then
          printf '/research/experiment_template.json\n'
          for f in METHOD.md common.py proof.py scenarios.py targets.csv; do printf '/%s/r21/results/astra/%s\n' "$h" "$f"; done
        else
          printf '/research/acceptance_criteria.md\n'
          for f in PROTOCOL.md certificate.py; do printf '/research/mop_dynamic_policy/markowitz_kkt_n3/%s\n' "$f"; done
          for f in PROTOCOL.md run.py scenarios.py output/targets.csv; do printf '/%s/r21/results/sol_1/%s\n' "$h" "$f"; done
        fi ;;
      terra_a)
        market='marks.csv closes.csv'
        printf '/%s\n' "$h/r20/prefix_files.csv" "$h/r21/results/sol_2/output/prefix/holdings.csv" ;;
      terra_b)
        market=events.csv
        for scope in archive prefix; do
          for f in events open_rights; do printf '/%s/r21/results/terra_b/%s/%s.csv\n' "$h" "$scope" "$f"; done
        done ;;
      sol_2)
        market='marks.csv closes.csv events.csv'
        printf '/%s\n' "$z/outputs.csv" "$h/r21/postings.py" "$h/r21/all_events.csv" "$h/r21/results/sol_2/run.py" "$h/r21/results/sol_2/output/" "$h/r20/results/sol_2/run.py" ;;
    esac
    case "$role" in
      terra_a|terra_b|sol_2)
        for f in calendar archive_orders archive_fills; do printf '/%s/r20/prefix/%s.csv\n' "$h" "$f"; done
        if test "$role" != terra_b; then printf '/%s/r20/prefix/expected_cost.csv\n' "$h"; fi ;;
    esac
    for day in 2019-12-31 2020-01-31; do
      for f in $market; do printf '/%s/r21/market/%s/%s\n' "$h" "$day" "$f"; done
    done
  } | git sparse-checkout set --no-cone --stdin
  git checkout -q --detach "$rev"
  test ! -f .git/objects/info/alternates
  export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL='' PYTHONDONTWRITEBYTECODE=1
  test "$(git rev-parse HEAD)" = "$rev"
  test "$(git merge-base "$rev" "$base")" = "$base"
  git diff --exit-code "$base" HEAD -- . ":(exclude)$p"
  case "$role" in
    sol_1) py=$py_m ;;
    astra) py=$py_k ;;
    terra_a) py=/usr/bin/python3 ;;
  esac
  git rev-parse HEAD "HEAD:$p"
  "$py" --version
  run() { script=$1; shift; "$py" -I -B "$p/$script.py" "$@"; }
  if test "$role" != astra; then "$py" -I -B "$z/prepare.py" "$role" "$w/input"; fi
  case "$role" in
    terra_a)
      mkdir "$w/part" "$w/early" "$w/late"
      mv "$w/input/prefix" "$w/part/input"
      mv "$w/input/full" "$w/late/full"
      kit=14195d2ea72068f95c6942d8dad698f661245ab6122a25d85f680c51e72324e1
      run verify_manifest "$w/part/input/packets.csv" "$z/kit.csv" terra_a prefix/packets.csv
      run isolate_prefix "$w/part/input" "$w/early/out" "$w/late" . "$kit"
      run isolate_math "$w/part/input" "$w/late" . "$kit"
      run verify_manifest "$w/late/full/packets.csv" "$z/kit.csv" terra_a full/packets.csv
      run run "$w/late/full" "$w/late/out"
      run verify_outputs "$w/late/full" "$w/late/out"
      run independent_money check full "$w/late/full" "$w/late/out"
      run independent_packets single full "$w/late/full" "$z/kit.csv" "$p/packets.py"
      run overlap "$w/early/out" "$w/late/out"
      run independent_packets compare "$w/part/input" "$w/late/full"
      for f in fills expected_cost; do
        cmp "$w/early/out/$f.csv" "$p/first_answer/prefix/$f.csv"
        cmp "$w/late/out/$f.csv" "$p/first_answer/full/$f.csv"
      done
      run synthetic_tests
      run isolation_test "$p/isolate_prefix.py" .
      run compare_archive "$w/early/out" "$w/late/out" "$w/part/input/calendar.csv" "$h/r20/prefix/archive_fills.csv" "$h/r20/prefix/expected_cost.csv" "$w/comparison"
      run independent_archive check full "$w/late/out" "$h/r20/prefix"
      run independent_archive compare "$w/early/out" "$w/late/out"
      run archive_calendar_test "$p/compare_archive.py"
      shasum -a 256 -c "$p/SHA256SUMS.txt" > "$w/hashes.log" ;;
    terra_b)
      for scope in prefix full; do
        run run "$w/input/$scope" "$w/$scope"
        for f in events.csv open_rights.csv rights_diagnostics.csv summary.json; do
          cmp "$w/$scope/$f" "$p/fourth_attempt/$scope/$f"
        done
      done
      run synthetic_test
      run independent_review > "$w/review.json"
      cmp "$w/review.json" "$p/independent_review.json"
      run compare "$w/prefix" "$h/r21/results/terra_b/prefix" > "$w/short.json"
      run compare "$w/full" "$h/r21/results/terra_b/archive" > "$w/long.json"
      cmp "$w/short.json" "$p/comparison_prefix.json"
      cmp "$w/long.json" "$p/comparison_full.json" ;;
    sol_1)
      export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 MKL_NUM_THREADS=1
      for day in 2019-12-31 2020-01-31; do
        key=M_$day
        if test "$mode" = identical; then
          run run "$w/input/$key" "$w/$key"
          diff -ru "$p/output/$key" "$w/$key"
        else
          cp -R "$p/output/$key" "$w/$key"
        fi
        run verify "$w/input/$key" "$w/$key"
      done
      run compare "$PWD" "$w"
      run review/review_arithmetic "$w/input" "$p/output"
      run review/review_probes "$p/verify.py" "$w/input/M_2019-12-31" "$p/output/M_2019-12-31" ;;
    sol_2)
      sh "$p/review/review_release.sh" "$PWD" 9751ee5cc2aeab06344972a2c5c344566f6749d5 ac4665ca906059f7f71e5b422b5f21000c9ec70c "$py" ;;
    astra)
      set --
      if test "$mode" = identical; then set -- --replay; fi
      TMPDIR="$w/" PYTHON="$py" sh "$p/check.sh" "$@" ;;
  esac
  git status --porcelain > "$out/$role.status"
  test ! -s "$out/$role.status"
  echo "$role PASS ($mode)"
)
for role in terra_a terra_b sol_1 sol_2 astra; do
  verify_role "$role" > "$out/$role.log" 2>&1 &
  echo "$role $!" >> "$out/jobs"
done
err=0
while read -r tag pid; do
  if wait "$pid"; then tail -n 1 "$out/$tag.log"
  else echo "$tag STOP" >&2; tail -n 6 "$out/$tag.log" | cut -c1-195 >&2; err=1; fi
done < "$out/jobs"
exit "$err"
