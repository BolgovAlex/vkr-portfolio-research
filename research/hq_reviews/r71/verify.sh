#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r71
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
for n in 59 60 61 62 63 64 65 66 67 68 69 70; do
    shasum -a 256 -c "research/hq_reviews/r$n/kit.sha256" > "$work/locks$n.log"
done
"$py" -B -I "research/hq_reviews/r70/extract.py" "$work/archive"
diff -qr "research/hq_reviews/r70/archive" "$work/archive"
"$py" -B -I "research/hq_reviews/r70/fields.py" "$work/fields.csv"
cmp "research/hq_reviews/r70/fields.csv" "$work/fields.csv"
"$py" -B -I -S "$p/control/audit_stop.py" "$work/control"
diff -qr "$p/control/facts" "$work/control"
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/joint.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
"$py" -B -I -S "$p/scale.py" "$work/factors"
diff -qr "$p/factors" "$work/factors"
"$py" -B -I -S "$p/layout.py" "$work/layout"
diff -qr "$p/layout" "$work/layout"
shasum -a 256 -c "$p/role.sha256" > "$work/role.log"
echo 'MATCH joint outputs and data for R71'
