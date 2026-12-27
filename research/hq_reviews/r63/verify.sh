#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r63
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 BLIS_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
for n in 59 60 61 62; do
    shasum -a 256 -c "research/hq_reviews/r$n/kit.sha256" > "$work/locks$n.log"
done
"$py" -B -I research/hq_reviews/r62/audit_annual.py research/hq_reviews/r62/annual_record
"$py" -B -I "$p/prefix.py" "$work/states"
diff -qr "$p/fixed" "$work/states"
"$py" -B -I "$p/months.py" "$work/study"
diff -qr "$p/study" "$work/study"
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/integration.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
echo 'MATCH joint outputs'
