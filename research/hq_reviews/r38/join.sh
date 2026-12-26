#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r38
work=$2/join
mkdir "$work"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for check in joint depth rights; do
    "$py" -I -B "$p/$check.py" "$work"
done
for name in cash.csv jobs.csv depth.csv rights.csv; do
    cmp "$p/inputs/$name" "$work/$name"
done
echo "MATCH 4 integration files"
"$py" -I -B "$p/prepare_short.py"
