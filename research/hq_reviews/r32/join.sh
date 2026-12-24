#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r32
work=$2/join
mkdir "$work"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for check in transfer scale events
do
    "$py" -I -B "$p/$check.py" "$work"
done
for name in handoff days scale changes events budgets
do
    cmp "$p/inputs/$name.csv" "$work/$name.csv"
done
echo "MATCH 6 HQ tables"
