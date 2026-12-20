#!/bin/sh
# Из корня репозитория в новый каталог для журналов
set -eu
out=$1
py=$2
py_n4=$3
py_a25=$4
mkdir "$out"
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
N=research/mop_dynamic_policy/robust_buy_reduction_n4
A=research/mop_dynamic_policy/observed_revaluation_a25
X=research/mop_dynamic_policy/a24_r17
E=research/individual_d22
R=research/hq_reviews/r18
(
  "$py" -I -S -B S09_M4/check.py
  echo PASS
) > "$out/M4" 2>&1 & m=$!
(
  "$py_n4" -I -B "$N/run.py" --root "$PWD" --check
  "$py_n4" -I -B "$N/review/review_oracle.py" "$PWD" > "$out/oracle.json"
  cmp "$out/oracle.json" "$N/review/review_oracle.json"
  "$py_n4" -I -B "$N/review/review_n4.py" "$PWD" > "$out/n4.log"
  cmp "$out/n4.log" "$N/review/review_n4.log"
  echo PASS
) > "$out/N4" 2>&1 & n=$!
(
  "$py_a25" -I -B "$A/verify.py" --check
  sh "$A/review/review_release.sh" "$PWD" bfa944efc894ea9b6c3384e00470e7c4c6cef7b1 "$py_a25" "$out/review"
  echo PASS
) > "$out/A25" 2>&1 & a=$!
(
  "$py" -B "$E/run_d22.py" --check
  "$py" -B "$E/test_d22.py"
  "$py" -B "$E/independent/verify_d22.py" > "$out/d22.json"
  cmp "$out/d22.json" "$E/independent/result.json"
  echo PASS
) > "$out/D22" 2>&1 & d=$!
(
  "$py" -I -B "$X/calc_2019_2020.py" --selftest
  "$py" -I -B "$X/calc_2019_2020.py" --check
  "$py" -I -B "$X/calc_2021.py" --check
  "$py" -I -B "$X/review_independent.py"
  echo PASS
) > "$out/A24" 2>&1 & x=$!
(
  "$py" -I -S -B "$R/radius.py"
  "$py" -I -S -B "$R/kelly.py"
  "$py" -I -S -B "$R/queues.py"
  "$py" -I -S -B "$R/review/verify_radius.py"
  "$py" -I -S -B "$R/review/independent_proofs.py"
  echo PASS
) > "$out/HQ" 2>&1 & h=$!
rc=0
for id in $m $n $a $d $x $h; do
  wait "$id" || rc=1
done
for q in M4 N4 A25 D22 A24 HQ; do
  printf '%s ' "$q"
  tail -1 "$out/$q" | cut -c1-260
done
exit "$rc"
