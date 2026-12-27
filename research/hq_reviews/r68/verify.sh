#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r68
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
for n in 59 60 61 62 63 64 65 66 67; do
    shasum -a 256 -c "research/hq_reviews/r$n/kit.sha256" > "$work/locks$n.log"
done
y=research/hq_reviews/r67/year3
"$py" -B -I "$y/audit.py" "$y/record"
"$py" -B -I "$y/figure.py" "$y/record/record/measures.json" > "$work/figure.svg"
cmp "$work/figure.svg" "$y/capital.svg"
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/joint.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
echo 'MATCH joint outputs'
