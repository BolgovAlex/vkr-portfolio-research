#!/bin/sh
set -eu
py=$1
a=research/hq_reviews/r204/acceptance
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
shasum -c -a 256 "$a/checks.sha256" >/dev/null 2>&1 || { echo 'STOP - версия описи' >&2; exit 1; }
"$py" -I -S -B "$a/../prepare.py"
"$py" -I -S -B "$a/test_joint.py"
"$py" -I -S -B "$a/joint.py"
"$py" -I -S -B tools/vkr.py --help >/dev/null
"$py" -ISB tools/vkr.py audit --example B/guard_half --without-ticket | grep -q "от -7,300000 до 6,710000"
