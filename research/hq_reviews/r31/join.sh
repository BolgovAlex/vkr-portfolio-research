#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r31
work=$2/join
mkdir "$work"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for check in chain failures dependencies
do
    "$py" -I -B "$p/$check.py" "$work"
done
for name in chain failures events exits
do
    cmp "$p/inputs/$name.csv" "$work/$name.csv"
done
echo "MATCH 4 HQ tables"
