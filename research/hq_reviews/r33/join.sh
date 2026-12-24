#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r33
work=$2/join
mkdir "$work"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for check in direct rights february
do
    "$py" -I -B "$p/$check.py" "$work"
done
for name in balances.csv blocks.csv direct.csv february.csv rights.csv H.account.json H.queue.json B.account.json B.queue.json M.account.json M.queue.json
do
    cmp "$p/inputs/$name" "$work/$name"
done
echo "MATCH 5 HQ tables and 6 snapshots"
