#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r100
a=$p/acceptance
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
shasum -a 256 -c "$a/checks.sha256" >/dev/null
shasum -a 256 -c "$p/inputs.sha256" >/dev/null
"$py" -I -B -m unittest discover -s "$p" -p test_prepare.py
"$py" -I -B "$p/prepare.py" "$out/shared"
diff -qr "$p/shared" "$out/shared"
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
diff -qr "$a/output" "$out/joint"
# Отдельная демонстрация принятого счета R68, без подстановки в R100
"$py" -I -B thesis/defense/build_portfolio.py "$out/portfolio.html"
cmp thesis/defense/portfolio.html "$out/portfolio.html"
