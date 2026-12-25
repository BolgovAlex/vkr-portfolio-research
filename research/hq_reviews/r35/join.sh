#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r35
work=$2/join
mkdir "$work"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for check in decision rights depth fixtures
do
    "$py" -I -B "$p/$check.py" "$work"
done
for name in limits.csv books.csv dependencies.csv depth.csv synthetic.json
do
    cmp "$p/inputs/$name" "$work/$name"
done
echo "MATCH 4 HQ tables and 1 synthetic file"
