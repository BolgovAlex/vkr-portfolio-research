#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r74
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
shasum -a 256 -c "$p/role.sha256" > "$work/next.log"
"$py" -B -I "$p/calendar_m04.py" "$work/m04"
diff -qr "$p/m04" "$work/m04"
echo 'MATCH R74 preparation, no portfolio states'
