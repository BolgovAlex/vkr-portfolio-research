#!/bin/sh
# Запуск из корня репозитория
set -eu
review_dir=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
compiler=${R40_REVIEW_CXX:-c++}
python=${R40_REVIEW_PYTHON:-python3.13}
"$compiler" -O3 -std=c++17 "$review_dir/binary.cc" -o "$work/binary"
"$python" -I -B "$review_dir/check.py" "$work/binary"
"$python" -I -B "$review_dir/boundary.py"
