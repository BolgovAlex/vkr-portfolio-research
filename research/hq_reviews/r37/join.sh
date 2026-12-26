#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r37
work=$2/join
mkdir "$work"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for check in decision depth calendar_check; do
    "$py" -I -B "$p/$check.py" "$work"
done
for name in rounding.csv blocked.csv depth.csv between.csv; do
    cmp "$p/inputs/$name" "$work/$name"
done
echo "MATCH 4 integration files"
