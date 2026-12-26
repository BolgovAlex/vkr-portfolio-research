#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r36
work=$2/join
mkdir "$work"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for check in cash payments depth stage; do
    "$py" -I -B "$p/$check.py" "$work"
done
for name in cash.csv february.csv payments.csv depth.csv workspaces.csv attempt.json; do
    cmp "$p/inputs/$name" "$work/$name"
done
echo "MATCH 6 integration files"
