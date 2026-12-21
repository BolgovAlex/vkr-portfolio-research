#!/bin/sh
# Из корня чистого клона. Передать CPython 3.13.2 и 3.13.16 с PyArrow 21.0.0
set -eu
p=research/hq_reviews/r26
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
"$1" -I -S -B "$p/replay.py" "$1" "$2"
"$1" -I -S -B "$p/accept.py"
"$1" -I -B "$p/terms.py"
"$1" -I -S -B "$p/test_join.py"
