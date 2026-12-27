#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r62
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
shasum -a 256 -c research/hq_reviews/r59/kit.sha256 > "$work/locks59.log"
shasum -a 256 -c research/hq_reviews/r60/kit.sha256 > "$work/locks60.log"
shasum -a 256 -c research/hq_reviews/r61/kit.sha256 > "$work/locks61.log"
"$py" -B -I "$p/test_gate.py"
"$py" -B -I "$p/test_scenario.py"
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/integration.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
"$py" -B -I "$p/quarter_inputs.py" "$work/fixed"
diff -qr "$p/fixed" "$work/fixed"
echo 'MATCH joint outputs'
