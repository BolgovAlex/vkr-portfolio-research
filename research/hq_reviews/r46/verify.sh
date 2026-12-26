#!/bin/sh
# Из корня чистого клона на итоговой ревизии со стандартной средой штаба
set -eu
py=${1:-python3.13}
p=research/hq_reviews/r46
work=${2:-$(mktemp -d)}
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
"$py" -I -B "$p/replay.py" "$work/roles"
"$py" -I -B "$p/joint.py" "$work/join"
"$py" -I -B "$p/fixtures.py" "$work/join"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for name in readiness.csv depth.csv slices.csv; do
    cmp "$p/inputs/$name" "$work/join/$name"
done
echo "MATCH readiness and two synthetic tables"
