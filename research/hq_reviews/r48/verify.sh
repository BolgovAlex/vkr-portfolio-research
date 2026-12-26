#!/bin/sh
# Из корня чистого клона на итоговой ревизии со стандартной средой штаба
set -eu
py=${1:-python3.13}
p=research/hq_reviews/r48
work=${2:-$(mktemp -d)}
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
"$py" -I -B "$p/replay.py" "$work/roles"
"$py" -I -B "$p/joint.py" "$work/join"
"$py" -I -B "$p/handoff.py" "$work/handoff"
"$py" -I -B "$p/test_allocate.py"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for name in headroom.csv; do
    cmp "$p/inputs/$name" "$work/join/$name"
done
for name in kit.csv shocks.csv buys.csv valuation.csv; do
    cmp "$p/inputs/$name" "$work/handoff/$name"
done
echo "MATCH headroom, kit, shocks, buys and valuation"
