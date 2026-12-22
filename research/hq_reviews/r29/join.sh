#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r29
work=$2/join
mkdir "$work"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for check in transfer barriers slots january
do
    "$py" -I -B "$p/$check.py" "$work"
done
"$py" -I -B "$p/test_transfer.py"
for name in transfers windows dependencies conditions slots january
do
    cmp "$p/inputs/$name.csv" "$work/$name.csv"
done
echo "MATCH 6 HQ tables"
