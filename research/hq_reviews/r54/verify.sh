#!/bin/sh
# Из корня чистого клона на итоговой ревизии со стандартной средой штаба
set -eu
py=${1:-python3.13}
p=research/hq_reviews/r54
work=${2:-$(mktemp -d)}
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
"$py" -I -B "$p/replay.py" "$work/roles"
"$py" -I -B "$p/ranking.py" "$work/order"
for name in ranking.csv issue_pairs.csv; do
    cmp "$p/inputs/$name" "$work/order/$name"
done
"$py" -I -B "$p/joint.py"
"$py" -I -B "$p/handoff.py" "$work/transfer"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for name in kit.csv universe.csv versions.csv events.csv certificate.csv packets.csv cash.csv old.csv; do
    cmp "$p/inputs/$name" "$work/transfer/$name"
done
