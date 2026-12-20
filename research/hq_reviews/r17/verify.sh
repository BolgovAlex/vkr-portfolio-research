#!/bin/sh
# Запуск из корня Git, журналы пишутся в новый каталог вне репозитория
set -eu
out=$1
PY=$2
PY_N3=$3
PY_A22=$4
R=research/hq_reviews/r17
mkdir "$out"
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
N=research/mop_dynamic_policy/markowitz_kkt_n3
A=research/mop_dynamic_policy/auction_position_a22
E=research/individual_d21
X=research/mop_dynamic_policy/a23_r16
(
  "$PY" -I -S -B S09_M3/run.py
  "$PY" -I -S -B S09_M3/review.py
  echo PASS
) > "$out/M3" 2>&1 & m=$!
(
  "$PY_N3" -I -B "$N/run.py" --root "$PWD" --check
  for x in review_january review_certificates; do
    "$PY_N3" -I -B "$N/review/$x.py" "$PWD" > "$out/$x.out"
    if [ "$x" = review_january ]; then ext=json; else ext=log; fi
    diff -q "$N/review/$x.$ext" "$out/$x.out"
  done
  echo PASS
) > "$out/N3" 2>&1 & n=$!
(
  "$PY_A22" -I -B "$A/verify.py" --witness
  "$PY_A22" -I -B "$A/verify.py" --check
  "$PY_A22" -I -B "$A/probes.py"
  "$PY_A22" -I -B "$A/review/compare_release.py" "$PWD" "$PWD/$A"
  echo PASS
) > "$out/A22" 2>&1 & a=$!
(
  for d in verify_inputs test_filter test_url_filter test_controlled_table test_bounded_request test_pinned_runner; do "$PY" -B "$E/$d.py"; done
  "$PY" -B "$E/pinned_runner.py" --verify
  "$PY" -B "$E/probe_nasdaq.py" --verify
  "$PY" -B "$E/verify_d21.py" --check
  echo PASS
) > "$out/D21" 2>&1 & d=$!
(
  "$PY" -I -B "$X/audit.py" --selftest
  "$PY" -I -B "$X/audit.py" --check
  "$PY" -I -B "$X/select_filings.py" --check
  "$PY" -I -B "$X/filter_13f.py" --selftest
  "$PY" -I -B "$X/extract_filing_headers.py" --selftest
  echo PASS
) > "$out/A23" 2>&1 & x=$!
(
  for check in limits observed queues participation review/limits; do
    "$PY" -I -S -B "$R/$check.py"
  done
  echo PASS
) > "$out/HQ" 2>&1 & h=$!
rc=0
for id in $m $n $a $d $x $h; do
  wait "$id" || rc=1
done
for q in M3 N3 A22 D21 A23 HQ; do
  printf '%s ' "$q"
  tail -1 "$out/$q"
done
exit "$rc"
