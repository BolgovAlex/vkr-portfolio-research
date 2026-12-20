#!/bin/sh
# Из корня чистой копии, без догрузки недостающих объектов
set -eu
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
py=$1
p=research/hq_reviews/r22
"$py" --version
"$py" -I -S -B "$p/join.py"
"$py" -I -S -B "$p/test_join.py"
"$py" -I -S -B "$p/test_inputs.py"
