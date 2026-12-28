#!/bin/sh
# Из корня чистой копии, CPython 3.13 со стандартной библиотекой
set -eu
py=$1
p=research/hq_reviews/r84
a=$p/acceptance
export GIT_NO_LAZY_FETCH=1
"$py" -I -B -c 'import sys; assert sys.version_info[:2] == (3,13)'
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
shasum -a 256 -c "$a/checks.sha256" >/dev/null
for role in astra sol_1 sol_2 sol_3 sol_4
do
    r=$p/results/$role
    shasum -a 256 -c "$p/$role.sha256" >/dev/null
    printf '%s\n' "$role"
    "$py" -I -B -m unittest discover -s "$r"
    "$py" -I -B "$r/run.py" "$PWD" "$out/$role"
    diff -qr "$r/output" "$out/$role"
done
"$py" -I -B -m unittest discover -s "$a"
"$py" -I -B "$a/joint.py" "$out/joint"
diff -qr "$a/output" "$out/joint"
