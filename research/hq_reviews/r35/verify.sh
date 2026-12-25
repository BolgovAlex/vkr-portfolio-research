#!/bin/sh
# Из корня чистой копии. CPython 3.13.2 и PyArrow 21.0.0
set -eu
py=${1:-python3.13}
p=research/hq_reviews/r35
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
work=$(mktemp -d)
echo "Work directory $work"
"$py" -I -B "$p/replay.py" "$work/roles"
sh "$p/join.sh" "$py" "$work"
