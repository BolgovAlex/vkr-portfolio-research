#!/bin/sh
# Из корня чистого клона на итоговой ревизии со стандартной средой штаба
set -eu
py=${1:-python3.13}
p=research/hq_reviews/r50
work=${2:-$(mktemp -d)}
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
"$py" -I -B "$p/replay.py" "$work/roles"
"$py" -I -B "$p/timing.py" "$work/order"
"$py" -I -B "$p/joint.py" "$work/join"
"$py" -I -B "$p/handoff.py" "$work/transfer"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for name in next_open.csv settlement.csv; do
    cmp "$p/inputs/$name" "$work/order/$name"
    cmp "$p/inputs/$name" "$work/join/$name"
done
for name in states.csv leaders.csv;do
    cmp "$p/inputs/$name" "$work/join/$name"
done
for name in kit.csv panel.csv trades.csv; do
    cmp "$p/inputs/$name" "$work/transfer/$name"
done
echo "MATCH paired calendars, 150 states, leaders and common development window"
