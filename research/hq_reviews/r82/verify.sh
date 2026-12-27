#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r82
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
for role in astra sol_1 sol_2 sol_3 sol_4; do
    shasum -a 256 -c "research/hq_reviews/r81/$role.sha256" > "$work/$role.log"
done
"$py" -B -I "$p/replay.py" "$work/roles"
mkdir "$work/new"
"$py" -B -I "$p/timeline.py" "$work/new"
"$py" -B -I "$p/joint.py" "$work/new/account.csv"
"$py" -B -I "$p/links.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
"$py" -B -I "$p/prepare.py" "$work/staged"
diff -qr "$p/shared" "$work/staged"
echo 'MATCH joint outputs and data from R81'
