#!/bin/sh
set -eu

if [ "$#" -ne 3 ]; then
    printf '%s\n' 'Usage: sh review_release.sh REPO REVIEWED_COMMIT PYTHON' >&2
    exit 2
fi
repo=$1
reviewed=$2
python=$3
module=research/hq_reviews/r21/results/sol_2
frozen=ff7b737a54931b9150eb2e149597977e55edcc21
assignment=a4bf36e469be70b011ec177a6ce06bb5e0c2e7b1
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
test ! -f "$repo/.git/objects/info/alternates"
test "$(git -C "$repo" rev-parse "$frozen^")" = "$assignment"
git -C "$repo" merge-base --is-ancestor "$frozen" "$reviewed"
git -C "$repo" merge-base --is-ancestor "$reviewed" HEAD
git -C "$repo" diff --check "$assignment" HEAD
git -C "$repo" diff --exit-code "$reviewed" -- "$module" ":(exclude)$module/review"
git -C "$repo" diff --exit-code "$assignment" HEAD -- . ":(exclude)$module"

"$python" -I -B "$repo/$module/verify.py"
"$python" -I -B "$here/independent.py" "$repo" "$repo/$module/output" "$repo/$module/output/prefix"
"$python" -I -B "$here/probe_cli.py" "$repo"
"$python" -I -B "$repo/$module/probes.py"
