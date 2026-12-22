#!/bin/sh
# Повтор только проверки стыков. Пять выходов штаба сверяются с Git
set -eu
py=$1
p=research/hq_reviews/r27
work=$2/handoff
mkdir "$work"
"$py" -I -S -B "$p/handoff.py" "$work"
"$py" -I -B "$p/gates.py" "$work"
"$py" -I -B "$p/test_handoff.py"
for name in decisions conditions settlement pfe october cash_checks
do
  cmp "$p/inputs/$name.csv" "$work/$name.csv"
done
echo "MATCH 6 HQ tables"
