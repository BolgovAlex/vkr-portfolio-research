#!/bin/sh
set -eu

if [ "$#" -ne 4 ]; then
    printf '%s\n' 'Usage: sh review_release.sh REPO REVIEWED_COMMIT FIRST_OUTPUT_COMMIT PYTHON' >&2
    exit 2
fi
repo=$1
reviewed=$2
first=$3
python=$4
hq=research/hq_reviews/r22
role=$hq/results/sol_2
frozen=348d896ecdf35b413fd9d69596d0ba0b3ec4b40b
assignment=c2643fa66bf20102c2f48ac7d2e881f3252ba2bf
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
test ! -f "$repo/.git/objects/info/alternates"
test "$(git -C "$repo" rev-parse "$frozen^")" = "$assignment"
git -C "$repo" merge-base --is-ancestor "$frozen" "$reviewed"
git -C "$repo" merge-base --is-ancestor "$reviewed" "$first"
git -C "$repo" merge-base --is-ancestor "$first" HEAD
git -C "$repo" diff --check "$assignment" HEAD
git -C "$repo" diff --exit-code "$assignment" HEAD -- . ":(exclude)$role"
git -C "$repo" diff --exit-code "$reviewed" HEAD -- "$role/run.py" "$role/packet_gate.py" "$role/probes.py" "$role/verify.py" "$role/fixtures"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
"$python" -I -B "$repo/$hq/prepare.py" sol_2 "$scratch/input"
"$python" -I -B "$repo/$role/run.py" "$scratch/input/prefix" "$scratch/output/prefix"
"$python" -I -B "$repo/$role/run.py" "$scratch/input/full" "$scratch/output/full"
"$python" -I -B "$here/independent.py" "$repo" "$scratch/input" "$scratch/output"
"$python" -I -B "$here/probe_cli.py" "$repo" "$scratch/input" "$scratch/output"
"$python" -I -B "$here/probe_synthetic.py" "$repo"
"$python" -I -B "$repo/$role/probes.py"
"$python" -I -B "$repo/$role/verify.py" repeat "$repo/$role/output"
