#!/bin/sh
set -eu
py=$1
a=research/hq_reviews/r220/acceptance
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
shasum -c -a 256 "$a/checks.sha256" >/dev/null 2>&1 || { echo 'STOP - версия описи' >&2; exit 1; }
"$py" -I -S -B "$a/../test_feed.py"
"$py" -I -S -B "$a/test_joint.py"
if test "${2:-}" = "--full"; then
    "$py" -ISB "$a/../prepare.py"
    "$py" -ISB "$a/joint.py" --full
else
    "$py" -ISB "$a/joint.py"
fi
"$py" -I -S -B tools/vkr.py --help >/dev/null
tmp=$(mktemp -d)
trap 'rm -f "$tmp/usa.html"; rmdir "$tmp"' EXIT
"$py" -ISB tools/vkr.py us --report "$tmp/usa.html"
cmp "$tmp/usa.html" "$a/output/report.html"
