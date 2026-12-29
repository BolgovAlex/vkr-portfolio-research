#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r86
a=$p/acceptance
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
shasum -a 256 -c "$a/checks.sha256" >/dev/null
shasum -a 256 -c "$p/baseline.sha256" >/dev/null
"$py" -I -B "$p/test_mask.py"
"$py" -I -B "$p/mask.py" "$out/base"
diff -qr "$p/baseline" "$out/base"
for role in astra sol_1 sol_2 sol_3 sol_4
do
    r=$p/results/$role
    shasum -a 256 -c "$p/$role.sha256" >/dev/null
    printf '%s\n' "$role"
    "$py" -I -B -m unittest discover -s "$r"
    "$py" -I -B "$r/run.py" "$PWD" "$out/$role"
    diff -qr "$r/output" "$out/$role"
done
"$py" -I -B "$a/joint.py" "$out/joint"
"$py" -I -B "$a/figure.py" "$out/joint"
diff -qr "$a/output" "$out/joint"
