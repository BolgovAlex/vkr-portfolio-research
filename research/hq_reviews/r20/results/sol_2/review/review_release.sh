#!/bin/sh
set -eu

if [ "$#" -ne 3 ]; then
    printf '%s\n' 'Usage: sh review_release.sh REPO REVIEWED_COMMIT PYTHON' >&2
    exit 2
fi
repo=$1
reviewed=$2
python=$3
base=research/hq_reviews/r20
module=$base/results/sol_2
frozen=1c7472d2332238c8442d74c1088807a064b5c4b2
assignment=908fab4ccc6e0c4f2e26636b59968602659f3984
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
test ! -f "$repo/.git/objects/info/alternates"
test "$(git -C "$repo" rev-parse "$frozen^")" = "$assignment"
git -C "$repo" merge-base --is-ancestor "$frozen" "$reviewed"
git -C "$repo" merge-base --is-ancestor "$reviewed" HEAD
git -C "$repo" diff --check "$assignment" HEAD
git -C "$repo" diff --exit-code "$reviewed" -- "$module" ":(exclude)$module/review"
git -C "$repo" diff --exit-code "$assignment" HEAD -- . ":(exclude)$module"

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
"$python" -I -S -B "$repo/$base/role.py" prepare sol_2 "$scratch/input"
"$python" -I -B "$repo/$module/run.py" "$scratch/input" "$scratch/output"
"$python" -I -S -B "$repo/$base/role.py" check sol_2 "$scratch/output"
"$python" -I -B "$here/independent.py" "$repo" "$scratch/output/expected_daily.csv"
"$python" -I -B "$here/probe_cli.py" "$repo"
"$python" -I -B "$repo/$module/verify.py"
"$python" -I -B "$repo/$module/probes.py"
