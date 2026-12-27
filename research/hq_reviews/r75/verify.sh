#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r75
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
shasum -a 256 -c "research/hq_reviews/r74/role.sha256" > "$work/role.log"
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/joint.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
"$py" -B -I "research/hq_reviews/r74/calendar_m04.py" "$work/m04"
diff -qr "research/hq_reviews/r74/m04" "$work/m04"
"$py" -B -I "$p/m04_runtime/test_budget.py"
echo 'MATCH joint outputs and data from R74'
