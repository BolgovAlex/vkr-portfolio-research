#!/bin/sh
set -eu
py=$1
a=research/hq_reviews/r203/acceptance
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
shasum -c -a 256 "$a/checks.sha256" >/dev/null 2>&1 || { echo 'STOP - версия описи' >&2; exit 1; }
"$py" -I -S -B "$a/../prepare.py"
"$py" -I -S -B "$a/test_joint.py"
"$py" -I -S -B "$a/joint.py"
"$py" -I -S -B tools/vkr.py --help >/dev/null
"$py" -I -S -B tools/vkr.py execution B 2020-04-30 >/dev/null
"$py" -I -S -B tools/vkr.py execution B 2020-04-30 --report --issue CUSIP.023135106 | grep -q '126,520000'
