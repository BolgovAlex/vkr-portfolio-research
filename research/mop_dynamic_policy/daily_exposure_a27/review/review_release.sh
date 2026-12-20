#!/bin/sh
set -eu

if [ "$#" -ne 4 ]; then
    printf '%s\n' 'Usage: sh review_release.sh REPO REVIEWED_COMMIT PYTHON NEW_DIRECTORY' >&2
    exit 2
fi
repo=$1
reviewed=$2
python=$3
result=$4
module=research/mop_dynamic_policy/daily_exposure_a27
frozen=51370553cf3a4a058d2c5d30f0c8abad2d914785
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

git -C "$repo" merge-base --is-ancestor "$frozen" "$reviewed"
git -C "$repo" merge-base --is-ancestor "$reviewed" HEAD
git -C "$repo" diff --check "$frozen" "$reviewed"
git -C "$repo" diff --exit-code "$reviewed" -- "$module" ":(exclude)$module/review"
test ! -f "$repo/.git/objects/info/alternates"
mkdir -- "$result"
"$python" -I -B "$repo/$module/verify.py" --check
"$python" -I -B "$repo/$module/probes.py"
"$python" -I -B "$here/independent.py" "$repo" "$result/independent.json"
"$python" -I -B "$here/probe_candidate.py" "$repo/$module"
"$python" -I -B "$here/compare_candidate.py" "$result/independent.json" "$repo/$module/output"
