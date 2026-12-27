#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r69
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
for n in 59 60 61 62 63 64 65 66 67 68; do
    shasum -a 256 -c "research/hq_reviews/r$n/kit.sha256" > "$work/locks$n.log"
done
"$py" -B -I "$p/feed.py" "$work/slices.json"
cmp "$work/slices.json" "$p/slices.json"
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/comparison.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
"$py" -B -I "$p/panel.py" "$work/new/comparison.csv" > "$work/summary.svg"
cmp "$work/summary.svg" "$p/summary.svg"
echo 'MATCH joint outputs'
