#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r60
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
shasum -a 256 -c research/hq_reviews/r59/kit.sha256 > "$work/locks.log"
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/joint.py" "$work/new"
for name in stages slices synthetic; do
    cmp "$p/inputs/$name.csv" "$work/new/$name.csv"
done
"$py" -B -I "$p/chapter.py" "$work/study"
for name in daily.csv quarter.csv pairs.csv comparison.svg; do
    cmp "$p/study/$name" "$work/study/$name"
done
echo 'MATCH joint tables and chapter'
