#!/bin/sh
set -eu
py=$1
data=$2
a=research/hq_reviews/r172/acceptance
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
shasum -c -a 256 "$a/checks.sha256" >/dev/null
manifest="$PWD/research/hq_reviews/r132/local.sha256"
(cd "$data" && shasum -c -a 256 "$manifest") >/dev/null 2>&1 || {
    echo 'STOP - недоступны входы или нарушена опись' >&2
    exit 1
}
"$py" -I -B "$a/test_joint.py"
"$py" -I -B "$a/joint.py" "$data" | cmp - "$a/output/joint.json"
