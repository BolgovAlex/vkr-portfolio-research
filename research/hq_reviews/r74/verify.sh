#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r74
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
for n in 59 60 61 62 63 64 65 66 67 68 69 70 71 72 73; do
    shasum -a 256 -c "research/hq_reviews/r$n/kit.sha256" > "$work/locks$n.log"
done
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/joint.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
shasum -a 256 -c "research/hq_reviews/r73/role.sha256" > "$work/role.log"
"$py" -B -I "research/hq_reviews/r73/assemble.py" "$work/modules"
"$py" -B -I "research/hq_reviews/r73/test_assembly.py"
shasum -a 256 -c "$p/role.sha256" > "$work/next.log"
"$py" -B -I "$p/calendar_m04.py" "$work/m04"
diff -qr "$p/m04" "$work/m04"
echo 'MATCH joint outputs and data from R73'
