#!/bin/sh
set -eu
py=$1
p=research/hq_reviews/r23
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
"$py" --version
"$py" -I -S -B "$p/accept.py"
"$py" -I -S -B "$p/test_accept.py"
"$py" -I -S -B "$p/test_prepare.py"
if test "$#" -eq 2; then
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  "$py" -I -S -B "$p/prepare.py" "$2" "$tmp/input"
fi
