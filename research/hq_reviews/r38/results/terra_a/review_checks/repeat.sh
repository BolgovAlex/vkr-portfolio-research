#!/bin/sh
# Запуск из корня репозитория
set -eu
review_dir=$(cd "$(dirname "$0")" && pwd)
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
compiler=${R38_REVIEW_CXX:-c++}
python=${R38_REVIEW_PYTHON:-python3.13}
"$compiler" -O3 -std=c++17 "$review_dir/direct.cc" -o "$build/direct"
"$compiler" -O3 -std=c++17 "$review_dir/r37.cc" -o "$build/r37"
"$python" -I -B "$review_dir/verify.py" "$build/direct" "$build/r37"
"$python" -I -B "$review_dir/synthetic.py"
"$python" -I -B "$review_dir/audit.py"
