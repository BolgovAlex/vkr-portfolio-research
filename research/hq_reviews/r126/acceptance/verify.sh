#!/bin/sh
set -eu
py=$1
data=$2
p=research/hq_reviews/r126
a=$p/acceptance
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
shasum -a 256 -c "$a/checks.sha256" >/dev/null
manifest="$PWD/$p/local.sha256"
(cd "$data" && shasum -a 256 -c "$manifest")
R126_DATA="$data" "$py" -I -B "$p/test_feed.py"
for role in astra sol_1 sol_2 sol_3 sol_4
do
    r=$p/results/$role
    shasum -a 256 -c "$p/$role.sha256" >/dev/null
    printf '%s\n' "$role"
    "$py" -I -B -m unittest discover -s "$r"
    "$py" -I -B "$r/run.py" "$PWD" "$out/$role" "$data"
    diff -qr "$r/output" "$out/$role"
done
R126_DATA="$data" "$py" -I -B -m unittest discover -s "$a"
"$py" -I -B "$a/joint.py" "$out/joint" "$data"
diff -qr "$a/output" "$out/joint"
