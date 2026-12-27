#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r61
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
shasum -a 256 -c research/hq_reviews/r59/kit.sha256 > "$work/locks59.log"
shasum -a 256 -c research/hq_reviews/r60/kit.sha256 > "$work/locks60.log"
"$py" -B -I "$p/terms.py" --test
"$py" -B -I "$p/probe.py" --test
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/joint.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
echo 'MATCH joint outputs'
