#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r30
work=$2/join
mkdir "$work"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for check in joint events coverage
do
    "$py" -I -B "$p/$check.py" "$work"
done
for name in early short decisions june gaps windows
do
    cmp "$p/inputs/$name.csv" "$work/$name.csv"
done
echo "MATCH 6 HQ tables"
