#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r37
work=$2/join
mkdir "$work"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for check in decision depth calendar_check bridge; do
    "$py" -I -B "$p/$check.py" "$work"
done
for name in rounding.csv blocked.csv depth.csv between.csv archive.json; do
    cmp "$p/inputs/$name" "$work/$name"
done
"$py" -I -B "$p/check_archive.py"
echo "MATCH 5 integration files"
