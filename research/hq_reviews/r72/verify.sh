#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r72
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
for n in 59 60 61 62 63 64 65 66 67 68 69 70 71; do
    shasum -a 256 -c "research/hq_reviews/r$n/kit.sha256" > "$work/locks$n.log"
done
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/joint.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
shasum -a 256 -c "research/hq_reviews/r71/role.sha256" > "$work/role.log"
echo 'MATCH joint outputs and data from R71'
"$py" -B -I -S "$p/test_prices.py"
"$py" -B -I -S "$p/prepare_prices.py" "$work/prices"
diff -qr "$p/prices" "$work/prices"
echo 'MATCH static prices, 0 portfolio calls'
