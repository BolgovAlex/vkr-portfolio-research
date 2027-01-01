#!/bin/sh
set -eu
py=$1
a=research/hq_reviews/r160/acceptance
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
shasum -c -a 256 "$a/checks.sha256" >/dev/null
"$py" -I -S -B "$a/test_joint.py"
"$py" -I -S -B "$a/joint.py" | cmp - "$a/output/joint.json"
