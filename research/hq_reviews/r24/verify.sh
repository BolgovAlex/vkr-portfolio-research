#!/bin/sh
# Проверка из чистого клона. Передать Python и каталог трех исходных ZIP
set -eu
py=$1
cache=$2
p=research/hq_reviews/r24
z=research/hq_reviews/r23
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
"$py" --version
"$py" -I -S -B "$z/prepare.py" "$cache" "$out/input"
"$py" -I -S -B "$p/accept.py" "$out/input"
"$py" -I -S -B "$p/test_accept.py" "$out/input"
"$py" -I -S -B "$p/prepare.py"
"$py" -I -S -B "$p/test_prepare.py"
