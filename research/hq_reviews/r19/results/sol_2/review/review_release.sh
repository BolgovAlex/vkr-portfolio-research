#!/bin/sh
set -eu

if [ "$#" -ne 3 ]; then
    printf '%s\n' 'Usage: sh review_release.sh REPO REVIEWED_COMMIT PYTHON' >&2
    exit 2
fi
repo=$1
reviewed=$2
python=$3
module=research/hq_reviews/r19/results/sol_2
frozen=c5bbdc1e5b24c153479b254d8e269044ecfacf57
assignment=3a10cbb6ce77641b5bd4973550cb4a222263ed6e
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
test ! -f "$repo/.git/objects/info/alternates"
test "$(git -C "$repo" rev-parse "$frozen^")" = "$assignment"
git -C "$repo" merge-base --is-ancestor "$frozen" "$reviewed"
git -C "$repo" merge-base --is-ancestor "$reviewed" HEAD
git -C "$repo" diff --check "$assignment" HEAD
git -C "$repo" diff --exit-code "$reviewed" -- "$module" ":(exclude)$module/review"
git -C "$repo" diff --exit-code "$assignment" HEAD -- . ":(exclude)$module"
"$python" -I -B "$repo/$module/archive_check.py" --check
"$python" -I -B "$repo/$module/probes.py"
"$python" -I -B "$here/independent.py" "$repo"
"$python" -I -B "$here/probe_cli.py" "$repo"
