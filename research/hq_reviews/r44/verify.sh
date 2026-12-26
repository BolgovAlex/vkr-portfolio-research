#!/bin/sh
# Из корня чистого клона на итоговой ревизии со стандартной средой штаба
set -eu
py=${1:-python3.13}
p=research/hq_reviews/r44
work=${2:-$(mktemp -d)}
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
"$py" -I -B "$p/replay.py" "$work/roles"
"$py" -I -B "$p/joint.py" "$work/join"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for name in cash.csv preflight.csv conditions.csv synthetic.csv rankings.csv; do
    cmp "$p/inputs/$name" "$work/join/$name"
done
echo "MATCH 5 integrated tables"
