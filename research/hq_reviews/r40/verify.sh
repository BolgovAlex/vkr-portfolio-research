#!/bin/sh
# Из корня чистого клона после получения исходной ревизии задания
set -eu
py=${1:-python3.13}
p=research/hq_reviews/r40
work=${2:-$(mktemp -d)}
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
shasum -a 256 -c research/hq_reviews/r39/inputs/evidence.sha256
"$py" -I -B research/hq_reviews/r39/check_decision.py
"$py" -I -B "$p/test_bounds.py"
"$py" -I -B "$p/replay.py" "$work/roles"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for name in limits.csv fe.csv forecast.csv depth.csv combined.csv; do
    cmp "$p/inputs/$name" "$work/roles/join/$name"
done
echo "MATCH 5 integrated tables"
