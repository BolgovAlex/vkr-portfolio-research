#!/bin/sh
# Из корня репозитория в отдельный пустой каталог
set -eu
py=${1:-python3.13}
p=research/hq_reviews/us_chapter
work=${2:-$(mktemp -d)}
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
shasum -a 256 -c research/hq_reviews/r57/inputs/handoff.sha256
"$py" -I -B "$p/replay.py" "$work/roles"
"$py" -I -B "$p/integrate.py" "$work/result"
for name in accounts.csv pairs.csv; do
    cmp "$p/tables/$name" "$work/result/$name"
done
"$py" -I -B "$p/joint.py"
"$py" -I -B "$p/assemble.py" "$work/materials"
for name in CHAPTER.md DEFENSE.md; do
    cmp "$p/$name" "$work/materials/$name"
done
echo 'MATCH chapter and defense notes'
