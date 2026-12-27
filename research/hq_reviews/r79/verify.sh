#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r79
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
shasum -a 256 -c "research/hq_reviews/r78/role.sha256" > "$work/role.log"
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/joint.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
echo 'MATCH joint outputs and data from R78'
"$py" -B -I "$p/links.py"
shasum -a 256 -c "$p/signal_link.sha256"
"$py" -B -I -S "$p/bridge.py" "$work/shared"
diff -qr "$p/shared" "$work/shared"
for group in forecast ledger; do
    shasum -a 256 -c "$p/$group.sha256" > "$work/$group.log"
done
echo 'MATCH forecast and ledger packages from prepared data'
