#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r59
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
shasum -a 256 -c research/hq_reviews/r58/inputs/handoff.sha256
shasum -a 256 -c research/hq_reviews/r58/inputs/libraries.sha256
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/joint.py" "$work/new"
for name in balances forecasts handoff synthetic; do
    cmp "$p/inputs/$name.csv" "$work/new/$name.csv"
done
echo 'MATCH joint tables'
