#!/bin/sh
set -eu
py=$1
local_dir=$2
p=research/hq_reviews/r125
a=$p/acceptance
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
shasum -a 256 -c "$a/checks.sha256" >/dev/null
shasum -a 256 -c "$p/inputs.sha256" >/dev/null
"$py" -I -B -m unittest discover -s "$p" -p 'test_*.py'
shasum -a 256 -c "$p/sources.sha256" >/dev/null
manifest="$PWD/$p/local.sha256"
(cd "$local_dir" && shasum -a 256 -c "$manifest")
"$py" -I -B "$p/calendar125.py" "$out/calendar.csv"
cmp "$p/calendar.csv" "$out/calendar.csv"
for role in astra sol_1 sol_2 sol_3 sol_4
do
    r=$p/results/$role
    shasum -a 256 -c "$p/$role.sha256" >/dev/null
    printf '%s\n' "$role"
    "$py" -I -B -m unittest discover -s "$r"
    "$py" -I -B "$r/run.py" "$PWD" "$out/$role" "$local_dir"
    diff -qr "$r/output" "$out/$role"
done
R125_PAIRS="$local_dir" "$py" -I -B -m unittest discover -s "$a"
"$py" -I -B "$a/joint.py" "$out/joint" "$local_dir"
diff -qr "$a/output" "$out/joint"
