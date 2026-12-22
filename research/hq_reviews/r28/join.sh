#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r28
work=$2/join
mkdir "$work"
shasum -a 256 -c "$p/inputs/handoff.sha256"
"$py" -I -S -B "$p/connect.py" "$work"
"$py" -I -S -B "$p/hq_controls.py" "$work"
"$py" -I -S -B "$p/test_connect.py"
for name in links probe fixtures ready blockers
do
    cmp "$p/inputs/$name.csv" "$work/$name.csv"
done
echo "MATCH 5 HQ tables"
