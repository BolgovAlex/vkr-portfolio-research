#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r70
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
for n in 59 60 61 62 63 64 65 66 67 68 69; do
    shasum -a 256 -c "research/hq_reviews/r$n/kit.sha256" > "$work/locks$n.log"
done
"$py" -B -I "$p/extract.py" "$work/archive"
diff -qr "$p/archive" "$work/archive"
"$py" -B -I "$p/fields.py" "$work/fields.csv"
cmp "$p/fields.csv" "$work/fields.csv"
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/joint.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
echo 'MATCH joint outputs'
