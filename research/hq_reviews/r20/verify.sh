#!/bin/sh
# Из корня подготовленной копии
set -eu
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
dir=research/hq_reviews/r20
py=$1
"$py" -I -S -B "$dir/check.py"
"$py" -I -S -B "$dir/test_checks.py"
"$py" -I -S -B "$dir/prefix.py"
"$py" -I -S -B "$dir/test_roles.py"
