#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r80
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
for group in forecast ledger; do
    shasum -a 256 -c "research/hq_reviews/r79/$group.sha256" > "$work/$group.log"
done
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/joint.py" "$work/new"
"$py" -B -I "$p/links.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
shasum -a 256 -c "$p/panel/files.sha256" > "$work/panel.log"
"$py" -B -I "$p/test_realized.py"
"$py" -B -I "$p/realized.py" "$work/outcomes.csv"
cmp "$p/outcomes.csv" "$work/outcomes.csv"
echo 'MATCH joint outputs and data from R79'
