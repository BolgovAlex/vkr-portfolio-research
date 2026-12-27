#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r77
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
shasum -a 256 -c "research/hq_reviews/r76/role.sha256" > "$work/role.log"
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/joint.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
echo 'MATCH joint outputs and data from R76'

"$py" -B -I "$p/m04/check_record.py"
"$py" -B -I "$p/annual.py" "$work/annual"
diff -qr "$p/annual" "$work/annual"
echo 'MATCH annual outcomes and paired results'
