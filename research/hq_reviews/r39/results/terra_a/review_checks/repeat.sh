#!/bin/sh
# Запуск из корня репозитория
set -eu
review_dir=$(cd "$(dirname "$0")" && pwd)
python=${R39_REVIEW_PYTHON:-python3.13}
"$python" -I -B "$review_dir/check.py"
"$python" -I -B "$review_dir/interface.py"
"$python" -I -B "$review_dir/synthetic.py"
"$python" -I -B "$review_dir/synthetic.py" --force-fallback
"$python" -I -B "$review_dir/doubled.py"
