#!/bin/sh
# Из корня репозитория, после публикации первого выхода
set -eu
py=${PYTHON:-python3}
p=research/hq_reviews/r22
a=$p/results/astra
work=$(mktemp -d)
echo "WORK=$work"
"$py" -I -B "$p/prepare.py" astra "$work/input"
if [ "${1:-}" = "--replay" ]; then
    "$py" -I -B "$a/batch.py" "$work/input" "$work/replay"
    diff -ru "$a/first" "$work/replay"
elif [ "$#" -ne 0 ]; then
    echo "check.sh [--replay]" >&2
    exit 2
fi
mkdir "$work/proof"
for file in common.py inputs.json scenarios.py proof.py verify.py audit_cash.py audit_math.py; do
    cp "$a/$file" "$work/proof/"
done
for group in H_2019-12-31 B_2019-12-31 H_2020-01-31 B_2020-01-31; do
    for role in verify audit_math audit_cash; do
        "$py" -I -B "$work/proof/$role.py" "$work/input/$group" "$a/first/$group" > "$work/${role}_$group.log"
        cmp "$work/${role}_$group.log" "$a/checks/${role}_$group.log"
    done
    echo "PASS $group"
done
"$py" -I -B "$a/test_verify.py" "$work/input/H_2020-01-31" "$a/first/H_2020-01-31" > "$work/verify_mutations.json"
cmp "$work/verify_mutations.json" "$a/checks/verify_mutations.json"
for test in math_mutations cash_mutations; do
    "$py" -I -B "$a/$test.py" "$work/input" "$a/first" > "$work/$test.json"
    cmp "$work/$test.json" "$a/checks/$test.json"
done
"$py" -I -B "$a/compare.py" "$work/input" "$work/control"
for file in compare.json systems.csv lots.csv; do
    cmp "$work/control/$file" "$a/$file"
done
"$py" -I -B "$a/system_exact.py" "$a" > "$work/system_exact.log"
cmp "$work/system_exact.log" "$a/checks/system_exact.log"
"$py" -I -B "$a/synthetic.py" > "$work/synthetic.json"
cmp "$work/synthetic.json" "$a/synthetic.json"
echo "PASS Astra R22"
