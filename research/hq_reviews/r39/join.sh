#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r39
work=$2/join
mkdir "$work"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for check in joint finance market; do
    "$py" -I -B "$p/$check.py" "$work"
done
for name in january.csv exits.csv fees.csv combined.csv; do
    cmp "$p/inputs/$name" "$work/$name"
done
echo "MATCH 4 integration files"
