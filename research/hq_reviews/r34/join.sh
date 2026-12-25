#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r34
work=$2/join
mkdir "$work"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for check in ledger summary boundary march
do
    "$py" -I -B "$p/$check.py" "$work"
done
for name in daily.csv queues.csv next.csv summary.csv pairs.csv depth.csv exits.csv march.csv
do
    cmp "$p/inputs/$name" "$work/$name"
done
for model in H B M
do
    for part in account inventory queue
    do
        name="$model.$part.json"
        cmp "$p/inputs/$name" "$work/$name"
    done
done
echo "MATCH 8 HQ tables and 9 account, inventory and queue files"
