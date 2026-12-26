#!/bin/sh
# Из корня чистого клона на итоговой ревизии со стандартной средой штаба
set -eu
py=${1:-python3.13}
p=research/hq_reviews/r49
work=${2:-$(mktemp -d)}
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
"$py" -I -B "$p/replay.py" "$work/roles"
"$py" -I -B "$p/ordering.py" "$work/order"
"$py" -I -B "$p/joint.py" "$work/join"
"$py" -I -B "$p/handoff.py" "$work/transfer"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for name in order.csv order_cases.csv; do
    cmp "$p/inputs/$name" "$work/order/$name"
done
cmp "$p/inputs/availability.csv" "$work/join/availability.csv"
for name in kit.csv seed.json tape.json examples.json; do
    cmp "$p/inputs/$name" "$work/transfer/$name"
done
echo "MATCH order, order cases, availability and test data"
