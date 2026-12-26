#!/bin/sh
# Из корня чистого клона на итоговой ревизии со стандартной средой штаба
set -eu
py=${1:-python3.13}
p=research/hq_reviews/r47
work=${2:-$(mktemp -d)}
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
"$py" -I -B "$p/replay.py" "$work/roles"
"$py" -I -B "$p/joint.py" "$work/join"
"$py" -I -B "$p/handoff.py" "$work/handoff"
shasum -a 256 -c "$p/inputs/handoff.sha256"
for name in execution.csv comparisons.csv; do
    cmp "$p/inputs/$name" "$work/join/$name"
done
for name in kit.csv frames.csv; do
    cmp "$p/inputs/$name" "$work/handoff/$name"
done
echo "MATCH execution, comparisons, kit and frames"
