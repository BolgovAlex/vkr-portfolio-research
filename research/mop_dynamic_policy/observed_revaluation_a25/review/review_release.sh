#!/bin/sh
set -eu
[ "$#" -eq 4 ] || { printf '%s\n' 'Usage: review_release.sh GIT REVIEWED PY OUTPUT'; exit 2; }
review=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
repo=$1 checked=$2 py=$3 out=$4
module=research/mop_dynamic_policy/observed_revaluation_a25
frozen=e43813ad6a2fc708bb7d06c337bf9b90a2313653
expected=bfa944efc894ea9b6c3384e00470e7c4c6cef7b1
test "$checked" = "$expected"
test "$(git -C "$repo" rev-parse "$checked^")" = "$frozen"
git -C "$repo" merge-base --is-ancestor "$checked" HEAD
git -C "$repo" diff --check "$frozen" "$checked"
# Compare the published calculation paths even if HEAD also contains this review.
listed=$(git -C "$repo" ls-tree -r "$checked" "$module")
test -n "$listed"
while read -r mode type blob name; do
    [ "$type" = blob ]
    [ "$(git -C "$repo" hash-object --no-filters "$repo/$name")" = "$blob" ]
done <<EOF
$listed
EOF
mkdir "$out"
src="$repo/$module"
"$py" -I -B "$review/independent.py" "$repo" "$out/independent.json"
"$py" -I -B "$review/compare_candidate.py" "$repo" "$src"
"$py" -I -B "$review/probe_candidate.py" "$repo" "$src"
"$py" -I -B "$src/verify.py" --repo "$repo" --out "$out/reproduced"
"$py" -I -B "$src/probes.py"
diff -rq "$src/output" "$out/reproduced"
printf '%s\n' 'PASS: revision checked, independent comparison, nine byte-identical published outputs'
