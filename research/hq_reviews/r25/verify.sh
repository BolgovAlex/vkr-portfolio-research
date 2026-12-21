#!/bin/sh
# Из корня репозитория, после получения файлов Git. Новый поиск не нужен
set -eu
py=$1
p=research/hq_reviews/r25
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
"$py" -I -S -B research/hq_reviews/r24/prepare.py
for script in accept test_accept; do
    "$py" -I -S -B "$p/$script.py"
done
sh "$p/preflight.sh" "$py"
"$py" -I -S -B "$p/pilot.py" audit
for script in bridge prepare test_prepare; do
    "$py" -I -S -B "$p/$script.py"
done
