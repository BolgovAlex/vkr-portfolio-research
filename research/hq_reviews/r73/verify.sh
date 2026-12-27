#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r73
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
for n in 59 60 61 62 63 64 65 66 67 68 69 70 71 72; do
    shasum -a 256 -c "research/hq_reviews/r$n/kit.sha256" > "$work/locks$n.log"
done
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/joint.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
shasum -a 256 -c "research/hq_reviews/r72/role.sha256" > "$work/role.log"
shasum -a 256 -c "$p/role.sha256" > "$work/next.log"
"$py" -B -I "$p/assemble.py" "$work/modules"
"$py" -B -I "$p/test_assembly.py"
echo 'MATCH joint outputs and data from R72'
