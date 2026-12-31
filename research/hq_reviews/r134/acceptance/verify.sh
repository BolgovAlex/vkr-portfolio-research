#!/bin/sh
set -eu
py=$1
data=$2
p=research/hq_reviews/r134
a=$p/acceptance
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
shasum -c -a 256 "$a/checks.sha256" >/dev/null
manifest="$PWD/research/hq_reviews/r132/local.sha256"
(cd "$data" && shasum -c -a 256 "$manifest")
"$py" -I -B "$p/baseline.py" | cmp - "$p/baseline.csv"
"$py" -I -B "$p/test_feed.py"
for role in astra sol_1 sol_2 sol_3 sol_4
do
    r=$p/results/$role
    shasum -a 256 -c "$p/$role.sha256" >/dev/null
    printf '%s\n' "$role"
    "$py" -I -B -m unittest discover -s "$r"
    "$py" -I -B "$r/run.py" "$PWD" "$out/$role" "$data"
    diff -qr "$r/output" "$out/$role"
done
"$py" -I -B "$a/test_joint.py"
"$py" -I -B "$a/joint.py" "$data" | cmp - "$a/output/joint.json"
