#!/bin/sh
set -eu
py=${1:-python3.13}
work=${2:-$(mktemp -d)}
p=research/hq_reviews/r81
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1
for group in score tape; do
    shasum -a 256 -c "research/hq_reviews/r80/$group.sha256" > "$work/$group.log"
done
"$py" -B -I research/hq_reviews/r80/results/sol_1/test_r80.py \
    TransitionTests.test_new_active_with_unknown_price_or_mark_can_be_held
"$py" -B -I "$p/replay.py" "$work/roles"
"$py" -B -I "$p/joint.py" "$work/new"
"$py" -B -I "$p/links.py" "$work/new"
diff -qr "$p/inputs" "$work/new"
"$py" -B -I "$p/prepare.py" "$work/staged"
diff -qr "$p/shared" "$work/staged"
echo 'MATCH joint outputs and data from R80'
