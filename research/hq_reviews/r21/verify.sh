#!/bin/sh
# Из корня репозитория после загрузки нужного среза
set -eu
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
py=$1
"$py" -I -S -B research/hq_reviews/r21/assemble.py
"$py" -I -S -B research/hq_reviews/r21/test_chains.py
"$py" -I -S -B research/hq_reviews/r21/check_market.py
if test "$#" -ge 2; then
  "$2" -I -B research/hq_reviews/r21/market.py
fi
