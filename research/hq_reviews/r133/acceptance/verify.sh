#!/bin/sh
set -eu
py=$1
data=$2
p=research/hq_reviews/r133
a=$p/acceptance
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
shasum -a 256 -c "$a/checks.sha256" >/dev/null
manifest="$PWD/research/hq_reviews/r132/local.sha256"
(cd "$data" && shasum -a 256 -c "$manifest")
R133_DATA="$data" "$py" -I -B -m unittest discover -s "$p"
for role in astra sol_1 sol_2 sol_3 sol_4
do
    r=$p/results/$role
    shasum -a 256 -c "$p/$role.sha256" >/dev/null
    printf '%s\n' "$role"
    "$py" -I -B -m unittest discover -s "$r"
    "$py" -I -B "$r/run.py" "$PWD" "$out/$role" "$data"
    diff -qr "$r/output" "$out/$role"
done
R133_DATA="$data" "$py" -I -B -m unittest discover -s "$a"
"$py" -I -B "$a/joint.py" "$data" "$out/joint"
"$py" -I -B "$a/render.py" "$out/joint"
diff -qr "$a/output" "$out/joint"
